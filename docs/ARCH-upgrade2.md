# 架构设计：完整升级（upgrade2）—— 五条工作流 U-A…U-E

| 项 | 值 |
| --- | --- |
| 项目 | ai-novel-generator |
| 仓库 | `C:/Users/h'h'h/WorkBuddy/Worktrees/ai-novel-generator/feat-resume-push-2026-10-dac358ce` |
| 基线 HEAD | `87c3ef4`（`docs/PRD-upgrade2.md`，876 行），父 `c072779` |
| 分支 | `workbuddy/feat-resume-push-2026-10-dac358ce` |
| 门禁口径 | **6374** · **只在最后统一跑一次**（用户明确要求） |
| 需求来源 | `docs/PRD-upgrade2.md`（唯一，编号 `UA*`/`UB*`/`UC*`/`UD*`/`UE*`） |
| 前置文档 | `docs/ARCH-core3.md`（共享约定与风格）、`docs/ARCH-core3-p1p2.md`、`docs/IMPLEMENTATION-core3-p1p2.md` |
| 已拍板 | Q1 拆判据 / Q2 层数≤3 / Q3 允许改 `story_plan.py` 模型（带默认值）/ Q4 确定性 SVG / Q5 `exec_event` 与 `steps` 并存 |

---

## 0. 开工前必须知道的坑（已取证，带 `文件:行号`）

> 这一节是本文档最高价值的部分。**每一条都是读代码发现的、PRD 未覆盖或取证有偏差的地方。**

| # | 坑 | 证据 | 后果 | 处置 |
| --- | --- | --- | --- | --- |
| **Z1** | **前端不是「零图片资源」**：`frontend/public/bindings/` 有 **13 张 webp（约 916 KB）**，其中 `harbour/lake/mist` 3 张已被 `TheatreView.vue:860` / `StoryPlanView.vue:861,875` 引用，**另 10 张零引用**（`0.webp`–`5.webp`、`celestial`、`express`、`midnight`、`orchard`） | `ls frontend/public/bindings` | PRD §3.1 说「`frontend/public/` 只有 `favicon.svg`」→ 按「从零造图」做会**重复造轮子**，还浪费已有的 10 张资产 | U-B 改为**「复用已有 webp + 确定性 SVG 补充」**（§2.3）。`proceduralArt` 仍要写（角色印记/道具/无对应素材的场景/收集物卡面），但 `sceneBackdrop` 优先映射到已有 webp |
| **Z2** | **改 `ai_flavor_catalog.RULES` 的条数会撞 10 处断言，不是 5 处** | `tests/test_qa_core3_p1p2.py:53`（`==35`）`:63`（`==35`）`:71`（`==34`）`:82`（`==35`）`:84`（`==35`）`:490`（`==35`）；`tests/test_qa_core3_p1p2.py:45` **`GOLDEN_COUNTS` 黄金基线**；`backend/tests/test_qa_core3_deslop.py:78`（`==35`）`:79`（`==34`）；`backend/tests/test_ai_flavor_catalog.py:286`（`==34`） | 只改「5 处 `==35`」→ 另外 5 处（`:71` 的 `==34`、`deslop:78/79`、`ai_flavor_catalog:286`、`GOLDEN_COUNTS`）全红 | §4.2 给出**完整清单与逐处新值**。**断言一律保持 `==` 精确数字**，不许改 `len(RULES)`、不许 skip |
| **Z3** | **`p_lyric_close` 不能进 `RULES`，否则规则数是 40 不是 39** | `ai_flavor_catalog.py:161`（`RULES` 35 条）；`PRD §5.3` 表里还有 `p_blank_space` / `n_theme_statement` | 39 vs 40 对不上会让「口径数字」这一轮白对 | **设计决定**：UD2 的 4 条进 `RULES`（35→**39**）；`p_lyric_close` 进**独立元组 `POSITIVE_RULES`**（不进 `RULES`）→ ① 规则数恰好 39（与 team-lead 给的数字一致）；② `enforced` 计算只遍历 `RULES` → **VD6「永不进 enforced」在构造上免费成立**、可源码级断言；③ 不能被豁免（豁免一个正向指标毫无意义）。详见 §4.1 |
| **Z4** | **`prompts.py` 有一份「逐字节黄金基线」测试**：`test_e1_byte_identical_without_override_vs_pre_change` 把新 prompt 的**已登记 delta 折回旧措辞**再与 `4227c73^` 逐字节比 | `tests/test_qa_attack_ai_flavor_loop.py:961-1100`（`:1083-1092` 折回；`:1009-1012` 的 delta 对里就含「总结句、抒情句」字样） | 改 `prompts.py:955/1547/1635` 后**该测试必红**，且折回表里 `:1009` 那条的 `old_frag` 也会失配 | 改措辞时**在 `v24_deltas` 之后追加一组新 delta 对**（`new_frag`=新措辞，`old_frag`=旧措辞），并把 `:1009` 那条的 `old_frag` 同步更新。**断言本身（`normalized == old_sys`）一字不改**（§4.4 有精确旧文→新文） |
| **Z5** | **`story.Plan.model_fields` 被当成 `patch` 的 scope 用**：`scope = ([body.section] if body.section else list(story.Plan.model_fields)) if draft else []` | `routers/story_plan.py:656`；`story_plan.py:200-205` `parse_turn` 里 `set(reply.patch) != set(scope)` | `Plan` 加 4 个字段 → `scope` 从 6 键变 10 键 → story-room 的「整理总纲」要求模型返回 10 个 patch key → **`tests/test_story_plan.py` 直接红**、线上也要求模型多吐 4 个它不该管的键 | 新增 **`story.PATCH_SECTIONS = ("overview","volumes","timeline","characters","relationships","threads")`**，`:656` 改用它。**`Section` Literal 与 `parse_turn` 一字不改**（§5.6） |
| **Z6** | **pipeline 的 `Plan.model_validate` 会把 `artifacts["time"]` 整个合进去**，而既有 pipeline 测试的 `_phase` 桩对**任何** role 都返回 `{"findings": []}` | `agents/story_plan_pipeline.py:1019-1022`（`plan = story.Plan.model_validate({**artifacts[...]...})`）；`tests/test_story_plan_pipeline.py:48-52` | 新增 `time` 角色后 `artifacts["time"] == {"findings": []}` → `Plan` 是 `extra="forbid"` → **`ValidationError`，`test_story_plan_pipeline.py` 全红** | `run()` 里做**防御式合并**：只取 `_TIME_KEYS = ("time_model","loop_layers","time_events","trick_points")` 四个键，其它键丢弃（§5.7）。**既有测试一行不用改** |
| **Z7** | `run()` 里 reviewer 的中文阶段标签是**硬下标字典** | `agents/story_plan_pipeline.py:1039-1043`（`checkpoint({...}[role], ...)`） | `_REVIEWERS` 加 `time_review` 后该字典缺 key → **`KeyError`** | 字典补 `"time_review": "时间结构与闭环 Agent 正在独立审查"`。`tests/test_story_plan_pipeline.py:36,188` 是动态遍历 `_REVIEWERS`，**不受影响** |
| **Z8** | `Finding.area` 是 5 值 `Literal` | `agents/story_plan_pipeline.py:64`（`area: Literal["causality","character","callback","pacing","knowledge"]`） | `time_review` 想标 `area="time"` 会被 pydantic 拒 | 给 Literal **加 `"time"`**（只增不改，老 artifact 反序列化不受影响；已核对无测试断言这 5 个值） |
| **Z9** | **SSE 的 `steps` 有 3 个出口，静态占位只是其中一个** | `routers/assistant.py:2660-2665`（占位）、`:2695-2699`（增量 `append:True`）、`:2809`（整轮覆盖）；前端 `AssistantWorkspace.vue:2689-2694` 靠 `meta === "进行中"` 清占位 | 只删后端占位：前端 `onlyPlaceholder` 判定永远为假（无害但成死代码）+ VA1 源码断言要求前端也不能留 `=== "进行中"` | 三处一起改：占位**换成** `exec_event{phase:"retrieving"}`；前端清占位改判 `phase`；`:2809` 的整轮覆盖**保留**（它是「检索过程」收敛） |
| **Z10** | **`thinking` 心跳在「等首帧」的空档里产不出来**：`for chunk in provider.stream_chat(...)` 里消费者阻塞在 `next()`，没有代码执行 | `routers/assistant.py:2884`；`llm/provider.py:1151` `stream_chat_events` | VA4 要求「6 秒无 delta → ≤12 条心跳、间隔≈500ms」→ 同步生成器做不到 | 新增 **`_iter_with_heartbeat(events, ...)`**：provider 迭代放后台线程推 `queue.Queue`，主生成器 `get(timeout=250ms)` 轮询，超时且距上次心跳 ≥500ms 就 yield 一条（§1.4） |
| **Z11** | `theatre.Opening` 加字段会改变 `/theatre` 的**幂等签名** | `routers/theatre.py:190-201`（`exclude` 机制，已有 `mode`/`continuity` 两个先例） | 新字段进签名 → 老客户端重放旧请求会 409 | 按既有先例：`if body.opening.difficulty == "default": opening_exclude["difficulty"] = True`（§3.5） |
| **Z12** | 骰子断言被锁死：`secrets.randbelow(20)` **恰好一次** + `difficulty == 12` | `tests/test_theatre.py`（core3 批次 3 的 `roll.assert_called_once_with(20)` 与 `dict(roll=12,difficulty=12,success=True)`） | 难度档「default」若不是 0 偏移 → 红 | 难度档只做 **DC 偏移**：`default 0 / light -2 / hard +3 / brutal +5`；`default` 下 `difficulty` 仍为 12、修正仍为 0（§3.5） |
| **Z13** | **U-C 的 UC3（地图）/ UC9（存档点）/ B18（送入正文）已有实现**（core3-p1p2 交付） | `TheatreView.vue:692-708`（`places-panel`/`place-chip`/`places-moves`）、`:709-713`（`theatre-to-writing`）、`:714-719`（`checkpoints`） | 按 PRD §4.1 取证当「缺口」重做 = 重复劳动 + 可能覆盖已通过的 vitest | UC3 **只补**「节点图（节点+邻接线+不可达灰显）」；UC9 **只补**「树形视图」；B18 已完成，UC 不碰。§3.1 有「已交付/真缺口」对账表 |

---

## 1. U-A：Agent 对话 · 真实执行可观测

### 1.1 目标与既有事实对齐

PRD §2.3 的协议直接采用。补充两处**取证校正**：

| PRD 说法 | 实际 | 影响 |
| --- | --- | --- |
| `thinking` 只在 `done` 里下发（`:3053`） | 是。**但 `provider.stream_chat` 已经把 reasoning 事件丢掉了**（`llm/provider.py:449-455` 只 yield `kind=="content"`） | 心跳需要改用 `provider.stream_chat_events`（§1.4），否则拿不到 `reasoning` 增量 |
| 前端 `liveSteps` 只保留 3 字段（`AssistantWorkspace.vue:960-966`） | 是。加字段只需扩 `.map()` | 无风险 |

### 1.2 事件协议（`exec_event`）

```jsonc
// SSE 帧：data: {"type":"exec_event", ...}
{
  "type": "exec_event",
  "seq": 7,                    // 本轮单调递增，从 1 起，不复用
  "phase": "tool",             // queued|retrieving|thinking|tool|writing|finalizing|done|error|needs_human
  "status": "ok",              // started|ok|failed|denied|cached|skipped|""
  "at_ms": 1234,               // 相对本轮开始（不是绝对时间戳）
  "tool": {                    // 仅 phase==="tool" 时存在
    "step": 2, "seq": 5, "name": "read_outline",
    "status": "ok", "latency_ms": 312, "cached": false,
    "args_preview": "chapter_range=1-3"
  },
  "thinking": {"chars": 1024, "elapsed_ms": 2100},   // 仅 phase==="thinking" 且是心跳时
  "message": ""                // phase==="error"/"denied" 时的人话
}
```

**字段来源（全部真实，不许新造）**

| 字段 | 来源（已核对） |
| --- | --- |
| `tool.step` / `seq` / `name` / `cached` | `assistant.py:1310-1319` 的 `entry`（`cached` 在 `:1397` 置 `True`） |
| `tool.status` | `entry["status"]`（`ok` / `denied` / `error`） |
| `tool.latency_ms` | `entry["latency_ms"]`（`:1421-1423` 并发路径、`:1445` 串行路径，`perf_counter` 实测） |
| `tool.args_preview` | `entry["arguments"]`（`:1314` 已 `_clip_with_mark(..., 300)`） |
| `thinking.chars` | 本轮流式收到的 `("reasoning", ...)` 增量累计字数（**不读 provider 内部 stats**，避免跨线程竞态） |
| `thinking.elapsed_ms` | `now - turn_started`（`time.monotonic()` 秒→ms） |
| `phase` | 后端状态机（§1.3） |

### 1.3 后端阶段状态机 `_ExecPhase`

```python
# backend/app/routers/assistant.py（新，放在 _sse_event 附近）
_PHASE_ORDER = ("queued", "retrieving", "thinking", "tool", "writing",
                "finalizing", "done", "error", "needs_human")
_EXEC_EVENT_LIMIT = 200          # 每轮总事件上限（VA7）
_THINK_INTERVAL_MS = 500         # 心跳间隔（VA4）
_THINK_HEARTBEAT_LIMIT = 20      # 心跳条数上限

class _ExecPhase:
    """SSE `exec_event` 的**唯一**发射器。纯内存状态机，不碰 DB。

    只有 `emit()` 会写 `seq`，保证**严格递增不复用**；只有 `phase()` 会改 phase，
    保证 `phase` 变化**必发**（不受任何节流）。
    """
    def __init__(self, t0: float): ...
    def phase(self, name: str, *, status: str = "", message: str = "") -> str | None
    def tool(self, entry: dict) -> str | None          # 发一条 phase="tool"，不合并
    def thinking(self, chars: int) -> str | None       # 到间隔才发，且 ≤ 上限
    def finish(self, phase: str, message: str = "") -> str | None
    def events_sent(self) -> int
    # 内部：_emit() 返回 _sse_event(...) 或 None（超 200 条只发 phase 汇总）
```

**状态机（PRD §2.3 原样）**

```
queued ──► retrieving ──► thinking ──► tool ──► writing ──► finalizing ──► done
                             ▲                    │
                             └────────────────────┘（工具轮结束回到 thinking）
                                                  └──► error / needs_human
```

**发射点（逐处落位，改现有代码的位置都标出来了）**

| 时机 | 位置 | 发什么 |
| --- | --- | --- |
| 生成器开始 | `assistant.py:2587` 附近（`event_stream()` 开头） | `phase("queued")` |
| 进入 `gather_attempted` | `:2660-2665`（**替换静态占位**） | `phase("retrieving")` + `phase("thinking")` |
| 上下文/附件/联网检索 | `:2739`、`:2753-2760`（联网检索那条 `steps`） | `phase("retrieving")` 各一次 |
| 每个工具完成 | `:1512-1518`（`yield ("event", {...})` 处） | **`_ExecPhase.tool(entry)`**（并保留原 `steps` 事件，见下） |
| 首次拿到 reasoning 增量 | `:2884` 流式循环内 | `phase("thinking")`（只发一次） |
| 首字前空档 | `_iter_with_heartbeat()` | `thinking(chars)` 心跳 |
| 第一个 content 增量 | `:2889` | `phase("writing")` |
| 流结束后收卡/落库前 | `:2903` 附近 | `phase("finalizing")` |
| 成功收尾 | `:3036`（`done` 之前） | `phase("done")` |
| 异常 | `:3075`（`error` 事件之前） | `phase("error", message=...)` |
| 有待确认卡 / 追问 | `:2990` 附近（`pending_actions` 非空时） | `phase("needs_human")`（**停止「正在工作」动效**） |

**Q5：`exec_event` 与 `steps` 并存。** 实现上**同一个 `entry` 发两条事件**（`steps` 保持原 3 字段形状 → 老前端与既有测试零影响；`exec_event` 带全字段）。`_qa_answer_with_tools_iter` 的 `yield ("event", {...})` **签名不变**，在 `assistant.py:2695` 消费处补发 `exec_event`（这样 `gather_only=True` 的 `/qa` 路径不受影响）。

### 1.4 `thinking` 心跳：`_iter_with_heartbeat`

**为什么必须用线程 + 队列**：`provider.stream_chat*` 是**同步生成器**，等首帧时消费者卡在 `next()`，没有代码能跑（Z10）。

```python
# backend/app/routers/assistant.py（新）
def _iter_with_heartbeat(events, *, turn, phase: _ExecPhase,
                         timeout_s: float = 0.25):
    """把 provider 的事件流放进后台线程，主生成器带超时轮询。

    Yields `("event", (kind, text))` 或 `("heartbeat", None)`。
    线程退出靠**队列哨兵**（`_END`），不用 `join()` 阻塞流——provider 抛异常
    也要能把异常送到主线程再抛（不能吞）。
    """
```

消费侧（`:2884` 替换 `for chunk in provider.stream_chat(...)`）：

```python
    for kind, payload in _iter_with_heartbeat(
            provider.stream_chat_events(stream_system, user),
            turn=turn, phase=phase):
        if kind == "heartbeat":
            frame = phase.thinking(reasoning_chars)      # 到间隔才返回非 None
            if frame:
                yield frame
            continue
        if kind == "reasoning":
            reasoning_chars += _cjk_len(payload)         # 只计字数，绝不落正文
            continue
        # content
        if not writing_started:
            writing_started = True
            yield phase.phase("writing")
        ... 原 `marker_filter` / `delta` 逻辑一行不改 ...
```

**线程安全**：线程只做「取事件 → `q.put`」，不碰 `phase`、不碰 DB、不碰 `sse`。主线程独占 `_ExecPhase`。

### 1.5 前端：三层收敛（L1/L2/L3）

#### 1.5.1 新组件 `frontend/src/components/ExecActivity.vue`（UA4 + UA8 + UA10）

```ts
const props = defineProps<{
  phase: ExecPhase;                 // queued|retrieving|thinking|tool|writing|finalizing|done|error|needs_human
  steps: ExecStep[];                // 来自 exec_event.tool（已按 seq 去重排序）
  thinking?: { chars: number; elapsed_ms: number } | null;
  durationMs?: number | null;       // 单轮耗时汇总（UA10）
  streaming: boolean;
}>();
```

| 层 | 呈现 | 数据 |
| --- | --- | --- |
| **L1 一行活动条**（`data-testid="exec-activity"`） | `读资料 2 项 · 思考 2.1s · 写正文` + `live-dot` 按 phase 换色/节律 | `phase` + `steps.length` + `thinking` |
| **L2 步骤列表**（`<details data-testid="exec-steps">`，默认折叠） | 每步 `图标 / name / 耗时徽标 / 状态徽标 / args_preview`；失败与 denied **留在原位**不消失 | `steps` |
| **L3 单步详情**（UA7，点开某步） | `Pretty`（`key: value`）/ `JSON`（`<pre>`）双视角切换；`cached` 显示「命中缓存」；`latency_ms` 显示毫秒；失败显示 `message` | `step.args_preview` + `tool_trace` |

**phase → 视觉节律**（借鉴 Claude Code 的 Spinner 状态机；全用 CSS 变量）

| phase | 动效 | token |
| --- | --- | --- |
| `queued` / `retrieving` | 快闪 shimmer | `--dur-1` 级循环（600ms 周期） |
| `thinking` | 慢闪 | 1600ms 周期 |
| `tool` | 旋转 | 已有 `spin` keyframes |
| `writing` | 光标闪烁 | 已有 `stream-blink`（`AssistantWorkspace.vue:5867`） |
| `finalizing` / `done` | 收成一行「耗时 x.y s · 工具 N 次」 | `--dur-3` 淡入 |
| `needs_human` | **停止一切「正在工作」动效**，改成静止的琥珀点 | — |

#### 1.5.2 `AssistantWorkspace.vue` 改动（最小侵入）

| 位置 | 改动 |
| --- | --- |
| `:955-966` `turn.liveSteps = raw.steps.map(...)` | 扩成 `{name, meta, detail}` **+ 不变**（老事件路径保留）；另建 `turn.execSteps` 从 `exec_event` 来 |
| `:2689-2694` `onlyPlaceholder = turn.liveSteps[0]?.meta === "进行中"` | **删除**。改成 `turn.execSteps = []`（首条 `exec_event` 到达即重置）→ **VA1 的源码断言**（源码中不再出现 `=== "进行中"`） |
| `:2639` `api.assistantChatStream(request, onDelta, onMeta, onSteps)` | 加第 5 个回调 `onExec(ev)`；`turn.phase` / `turn.execSteps` / `turn.thinking` 由它驱动 |
| `:5049-5054` render `thinking` 的 `v-if="!turn.loading && !turn.streaming"` | 改成 `v-if="turn.thinking && !turn.done"`（**流式期间就能看到**） |
| 模板 | 在 `turn` 气泡头部挂 `<ExecActivity :phase="turn.phase" :steps="turn.execSteps" ... />` |

`client.ts:1721-1750 assistantChatStream` 增加 `onExec?: (ev: ExecEvent) => void`，在 `ev.type === "exec_event"` 分支调用。

**前端去重（VA5）**：`turn.execSeen: Set<number>`，同 `seq` 重复到达丢弃；`execSteps` 按 `tool.seq` 排序（不是按到达顺序）。

### 1.6 UA9：文游页的真实进度（与 U-C 的 UC5 同源）

`TheatreView.vue:471-475` 的 `engine-protocol`「01 读取卡片 → 02 推理行动 → 03 裁决后果 → 04 记账与续接」**是写死的**。

**方案（不新增后端 SSE）**：文游一回合是**同步 POST**（`POST /theatre`），没有 SSE 流，所以不能用 `exec_event`。改用 **`round.progress`**（回合落库时写进 payload）：

```jsonc
// theatre_turn.payload["round"]["progress"]
[{"step": 1, "key": "read_cards",   "label": "读取卡片",   "ok": true,  "ms": 12},
 {"step": 2, "key": "actor_turns",  "label": "推理行动",   "ok": true,  "ms": 2310, "count": 2},
 {"step": 3, "key": "host_verdict", "label": "裁决后果",   "ok": true,  "ms": 1840},
 {"step": 4, "key": "apply_state",  "label": "记账与续接", "ok": true,  "ms": 8}]
```

**采集点**：`theatre.advance()` 里既有 4 段（`perf_counter` 打点）——`roster/freeze` 之外的 `public` 组装（①）、`ask(ACTOR..)` 循环（②）、`ask(HOST..)`（③）、`apply_turn/world` 落库（④）。`advance()` 返回 dict 增 `progress` 键（**只增键**）。

**前端**：`engine-protocol` 的 4 段改成 `v-for="step in last?.progress"`，`label` 与 `ms` 全部来自后端；**文案不再写死在 `.vue` 里**（VC5 的源码断言：源码中不含 `01 读取卡片` 等字面量）。没有 `progress`（老回合）→ 整段不渲染（不是回落硬编码）。

### 1.7 验收（对应 PRD VA1–VA7）

| 判据 | 断言方式 |
| --- | --- |
| VA1 | `tests/test_assistant_exec_events.py`：**源码级**——`Path("backend/app/routers/assistant.py").read_text()` 不含 `"模型正在选择只读工具"` 与 `"进行中"`；`AssistantWorkspace.vue` 不含 `=== "进行中"`；`TheatreView.vue` 不含 `01` + `读取卡片` 同行 |
| VA2 | 假 provider 走一次真实工具 → 收集的 SSE 里 ≥1 条 `exec_event{phase:"tool"}`，且 `tool.latency_ms` 是 `int`、`tool.cached` 是 `bool`、`tool.step`/`seq` 是 `int` |
| VA3 | 把 `phase` 序列抽出来：`[0]=="queued"`、`[-1] in ("done","error")`、相邻两个 phase 都在合法转移表里（不得 `queued→writing`） |
| VA4 | 假 provider 6 秒不出字 → 心跳 `1 <= n <= 12`、相邻 `at_ms` 差 ≈500（区间断言 `450..700`）、每条带 `elapsed_ms` 且单调增 |
| VA5 | `seq` 严格递增；把 3 条事件乱序 + 重复注入前端解析函数 → 去重后长度不变 |
| VA6 | 构造 `denied` 工具 → 返回事件 `status=="denied"`；前端组件断言该行**存在**且 `class` 不含 `danger`/`err` |
| VA7 | 构造 300 个工具调用 → `exec_event` 总数 ≤ 200，且仍以 `phase("done")` 收尾 |

---

## 2. U-B：前端视觉 / 动效 / 反馈

### 2.1 现状校正（Z1）

| PRD 说法 | 实际 |
| --- | --- |
| 「前端零图片资源」 | `frontend/public/bindings/` 有 13 张 webp（916 KB），3 张在用、**10 张零引用** |
| 「动效 token 只有一个 `--ease-out-quart`」 | 确认（`tokens.css:88`） |
| 「全站 keyframes 只有 2 个」 | 确认（`base.css:531` `skeleton-pulse`、`:542` `spin`）+ `TheatreView.vue:973-976` 自带 3 个且已有 `prefers-reduced-motion` 兜底 |

**结论**：U-B 的活是 ①**补动效语义分级**、②**补即时反馈**、③**让已有 10 张 webp 派上用场** + ④**新增确定性 SVG 生成器**（角色印记/道具/收集物/无对应素材的场景）。

### 2.2 动效 token 落 `tokens.css`

```css
/* frontend/src/style/tokens.css —— 追加到 :root（三套主题共用，不进主题块） */
  --dur-1: 90ms;      /* 悬停 / 按下 */
  --dur-2: 180ms;     /* 展开 / 折叠 */
  --dur-3: 320ms;     /* 进入 / 过场 */
  --dur-4: 700ms;     /* 强调 / 结果揭示 */
  --ease-standard: cubic-bezier(.2,.7,.2,1);
  --ease-out: cubic-bezier(.25,1,.5,1);
  --ease-in: cubic-bezier(.5,0,.75,0);
```

`base.css` 追加**全局** `prefers-reduced-motion` 兜底（VB3）：

```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 1ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 1ms !important;
    scroll-behavior: auto !important;
  }
}
```

> **注意**：`animation-duration: 1ms` 而不是 `animation: none` —— `animation: none` 会把**依赖 animation 结束事件**的动效卡住。既有 3 个 scoped keyframes 不受影响（`TheatreView.vue:976` 已有自己的 media query）。

**动效用途表**（VB4 要求「被至少 3 处引用」→ 实际 6 处）：

| 引用点 | token |
| --- | --- |
| `ExecActivity.vue` phase 节律 | `--dur-2` / `--dur-3` |
| `StateView.vue` 状态切换 | `--dur-3` + `--ease-standard` |
| `StatPanel.vue` 数值条 | `--dur-4` + `--ease-out` |
| `ItemGrid.vue` 数量徽标高亮 | `--dur-4` |
| 检定结算 `check-result` | `--dur-4` |
| 全局按钮 hover/active | `--dur-1` |

### 2.3 确定性 SVG 生成器 `frontend/src/utils/proceduralArt.ts`（UB2）

```ts
/** 场景底图：优先复用仓库已有 webp（Z1），无对应素材才返回内联 SVG。确定性。 */
export function sceneBackdrop(seed: string, mode: string): string
/** 角色印记：由姓名哈希取色相 + 字形，返回「篆印」风格 SVG（替换 `name[0]` 纯文字）。 */
export function characterSeal(name: string): string
/** 道具图标：几何化 SVG，按 kind + seed 取形状与配色。 */
export function itemGlyph(kind: string, seed: string): string
/** 收集物卡面（UC10 结局图鉴用）：由 turn_id + label 生成的卡片底。 */
export function collectibleCard(seed: string, label: string): string
```

**返回值契约**：全部返回 **字符串**（内联 SVG 或 `url(/bindings/x.webp)`），**不返回 DOM 节点** → 纯函数、可单测（VB1）、SSR 安全。

**确定性保证（VB1）**：
- 只允许 `hash32(seed)`（FNV-1a，纯整数运算，不依赖 `Math.random` / `Date`）；
- 浮点只保留 **2 位小数**（`toFixed(2)`）→ 跨平台逐字节一致；
- 数组/键的遍历顺序固定（不用 `Object.keys` 的无序遍历生成色阶）。

```ts
// 哈希与取模（唯一随机源，可单测）
export function hash32(input: string): number    // FNV-1a 32bit，返回无符号整数
```

**`sceneBackdrop` 的既有资产映射**（每款游戏/场景对应一张）：

| 条件 | 返回 |
| --- | --- |
| `mode` / `seed` 命中映射表（见 `SCENE_BACKDROP_MAP`） | `` `url(/bindings/${file}.webp)` `` |
| 未命中 | 内联 SVG（线性渐变 + 剪影，色调由 `hash32(seed)` 决定） |

`SCENE_BACKDROP_MAP`（**只用已存在文件**，别写错名）：`adventure→harbour`、`tabletop→lake`、`simulation→midnight`、`scene→mist`、`tavern→orchard`、`celestial/express/0..5` 留给 `seed` 哈希兜底 —— 具体取值工程师按 `ls frontend/public/bindings` 校准。

**无障碍（VB2）**：每个返回的 SVG 必须有 `role="img"` + `aria-label="…"`（叙述性用途）或 `aria-hidden="true"`（纯装饰）。`StateView` 的插图走 `aria-hidden="true"`（旁边已有文字）。

### 2.4 `StateView.vue` 三态统一组件（UB3）

```ts
const props = defineProps<{
  state: "loading" | "empty" | "error";
  title?: string;
  detail?: string;
  seed?: string;                 // 传给 proceduralArt 做插图（error 时用 error 色板）
  retryable?: boolean;
}>();
const emit = defineEmits<{ (e: "retry"): void }>();
```

- `loading` → `skeleton-pulse`（已有 keyframes）+ `aria-busy="true"`；
- `empty` → 插图（`aria-hidden`）+ `title`/`detail`；
- `error` → 插图 + `role="alert"` + 可选重试按钮（`data-testid="state-retry"`）；
- **成功/失败播报**用 `aria-live="polite"` 的隐藏区域（UB4）。

### 2.5 四类即时反馈（GB3）

| 反馈 | 形态 | 类名/属性（可测） |
| --- | --- | --- |
| 悬停 | 描边提亮 + `translateY(-1px)` | `.is-hover` / `:hover`（**不改布局**，只用 `transform`） |
| 按下 | `scale(.985)` + 内阴影 | `:active` |
| 成功 | 绿点 pulse 一次（`--dur-4`）+ 文案「已写入」 | `.feedback-ok` + `aria-live` |
| 失败 | 抖动一次（`--dur-3`）+ **行为保留** + 可读原因 | `.feedback-err` + `role="alert"` |

**只允许 `transform` / `opacity` 动画**（PRD §3.6 明确不做位移动画）。

### 2.6 验收（VB1–VB5）

- `frontend/tests/vitest/proceduralArt.test.ts`（新）：
  - `sceneBackdrop("同一seed","adventure")` 两次调用 `===`（逐字节）；不同 seed → 不同；
  - 每个生成串含 `role="img"`+`aria-label=` **或** `aria-hidden="true"`；
  - `hash32("a")` 是稳定整数、`hash32("a") !== hash32("b")`。
- `frontend/tests/vitest/stateView.test.ts`（新）：三态切换、`retry` 事件、`role="alert"` 只在 error。
- `tokens.css` 静态断言：`--dur-1..4` / `--ease-standard|out|in` 存在；全仓至少 3 个 `.vue`/`.css` 引用 `var(--dur-`。
- `prefers-reduced-motion`：`base.css` 含 `@media (prefers-reduced-motion: reduce)` 且内部含 `animation-duration`。

---

## 3. U-C：文游界面

### 3.1 已交付 / 真缺口对账（Z13，**不许重做已交付的**）

| 项 | 状态 | 证据 |
| --- | --- | --- |
| 世界状态面板（读后端投影） | ✅ 已交付 | `TheatreView.vue:110-116`（`worldState`/`worldGroups`/`worldCount`） |
| 地图面板（chips + 移动留痕） | ✅ 已交付（**但只有 chips，无节点图**） | `:692-708`（`places-panel`/`place-chip`/`places-moves`） |
| 存档点 | ✅ 已交付 | `:714-719`（`checkpoints`） |
| 一键送入正文（B18） | ✅ 已交付 | `:709-713`（`theatre-to-writing`） |
| 分区首页 `PlayHub` | ✅ 已交付 | `PlayHub.vue`（206 行） |
| **数值面板** | ❌ 缺 | 只有 4 张纯文字状态卡（`:463-469`） |
| **物品栏网格** | ❌ 缺 | 资源与道具挤在一张文字卡里 |
| **地图节点图**（节点/邻接线/不可达灰显） | ❌ 缺 | 现在只有「可达地点 chips」 |
| **检定结算动效** | ❌ 缺 | `:638-639` 纯文本 `检定 12 / 12 · 通过` |
| **静态流程条** | ❌ 缺（要删） | `:471-475` |
| 选项风险标签 | ❌ 缺 | `choices` 纯文本 |
| 会话级难度档 | ❌ 缺 | `_tabletop_check` 无档位 |
| 分支树视图 | ❌ 缺（只有 `branches`/`siblings` 平铺） | — |
| 结局图鉴 / 收集物 | ❌ 缺 | — |

### 3.2 每个块的**数据来源**（一律来自后端既有字段，不造新数据）

| 新块 | 组件 | 数据来自（**字段级**） |
| --- | --- | --- |
| **数值面板** UC1 | `components/play/StatPanel.vue` | `world_state.objects.character[name].after` 里的 `attributes`（`dict[str,int]`）与 `skills`（`dict[str,int]`）→ `play_world.render_for_prompt` 已把它们提到顶层（`play_world.py` 的 `render_for_prompt` 对 `character` 的 `attributes`/`skills` 做了提升）；**另**：`/play/sessions/{sid}` 的 `performance.rounds[i].check` 不含属性 → 属性只从 `world_state` 取。<br>未解锁：`play_world` 不返回 `attributes_missing` 时用 `rounds` 里出现过该角色 = 已解锁（**不新造字段**；若 `attributes_missing` 存在则灰显） |
| **物品栏网格** UC2 | `components/play/ItemGrid.vue` | `world_state.objects.item` / `.resource`：`after` 是 `{name, qty, unit, owner}`（`play_world.py:43` `_QUANTITY_KINDS`）；`depleted: true` → 显示「已用尽」；`mixed: true` → 显示「数量未跟踪」 |
| **地图节点图** UC3 | `components/play/PlaceMap.vue` | `world_state.places`：`nodes[name]`（含 `neighbors`）、`current`、`adjacency`、`moves`（`MoveLog`）。可达 = `nodes[current].neighbors`（`adjacency=="fallback_fully_connected"` 时全部可达）；**不可达节点灰显且 `disabled`** |
| **检定结算动效** UC4 | `TheatreView.vue` 内联 | `round.check = {roll, difficulty, success}`（三字段**不变**）；**动画结束后 DOM 仍含数字**（VC3） |
| **删除静态流程条** UC5 | `TheatreView.vue` | 换成 `round.progress`（§1.6，UA9 同源） |
| **选项风险标签** UC7 | `TheatreView.vue` | 新只读接口 `tabletop.preview_check(...)` → `{difficulty, modifier, need, probability, risk}`（§3.4）；选项本身来自 `round.choices`（既有） |
| **难度档** UC8 | `routers/play.py` + `rulesets/tabletop.py` | `play_session.payload["difficulty"]`（新键，4 值）+ `Opening.difficulty`（§3.5） |
| **分支树** UC9 | `TheatreView.vue` + `PlayHub.vue` | `/play/sessions/{sid}` 的 `performance`（`summary.parent_id/root/number`）+ `_tree_stats`（`routers/play.py:139`）+ `checkpoints` |
| **结局图鉴** UC10 | 新 `components/play/EndingGallery.vue` | 存档点（`checkpoints`）+ `summary.end === true` 的回合 + `proceduralArt.collectibleCard` 做卡面 |

### 3.3 三件组件的接口

```ts
// frontend/src/components/play/StatPanel.vue
const props = defineProps<{
  character: string;                                  // 角色名
  attributes: Record<string, number>;                 // 来自 world_state.objects.character[name].after.attributes
  skills: Record<string, number>;
  unlocked?: boolean;                                 // false → 灰显未解锁
  orientation?: "landscape" | "portrait";             // 借鉴易次元 340×480 / 670×450 的比例
}>();
```

```ts
// frontend/src/components/play/ItemGrid.vue
const props = defineProps<{
  items: { name: string; qty: number | null; unit: string; owner?: string;
           depleted?: boolean; mixed?: boolean }[];
  highlightKey?: string | null;                        // 数量刚变化的项 → --dur-4 高亮一次
}>();
```

```ts
// frontend/src/components/play/PlaceMap.vue
const props = defineProps<{
  places: WorldPlaces;                                 // 既有 TS 类型（api/theatre.ts:160）
  reachable: string[];                                 // = nodes[current].neighbors（全联通兜底时=全部）
  busy?: boolean;
}>();
const emits: { (e: "go", to: string): void }();
```

- 节点坐标：**确定性布局**（`proceduralArt.hash32(name)` 取角度 + 固定半径的圆环布局）→ 同数据同图、可单测、无外部布局库；
- 邻接线：`<line>`；不可达节点 `class="node is-locked"` + `disabled` + `aria-disabled="true"`（VC2）。

### 3.4 `preview_check`（UC7，复用 `resolve_check` 的同一份数学，**不复制第二套**）

```python
# backend/app/generation/rulesets/tabletop.py（新增，紧邻 resolve_check）
def _dc_and_modifier(*, actor_state, rules, attribute, skill, declared_dc):
    """`resolve_check` 与 `preview_check` 共用的难度与修正计算（**唯一一份**）。"""

def preview_check(*, actor=None, actor_state=None, rules=None,
                  attribute=None, skill=None, declared_dc=None) -> dict:
    """不掷骰的成功概率预告（风险标签）。

    Returns:
        {"difficulty": int, "modifier": int, "need": int,   # 需要掷出 ≥ need
         "probability": float,                              # 0..1（20 面均匀）
         "risk": "low"|"mid"|"high"}
    公式：`need = difficulty - modifier`；`probability = clamp(21 - need, 0, 20) / 20`。
          `probability >= 0.75 → low`；`>= 0.45 → mid`；否则 `high`。
    """
```

**改动 `resolve_check` 时不许改数值**：把 `difficulty` 与 `modifier` 的推导抽成 `_dc_and_modifier`，`resolve_check` 与 `preview_check` 都调它 —— **`resolve_check` 的外部行为必须逐字节不变**（有既有 `tests/test_rulesets_tabletop.py` 守着）。

前端调用：`POST /api/projects/{pid}/theatre/{tid}/preview-check`（新只读端点，body `{actor, attribute?, skill?}`）→ 返回 `preview_check` 结果。**只读、不写库**。

### 3.5 会话级难度档（UC8）

| 档位 | `difficulty` 值 | DC 偏移 |
| --- | --- | --- |
| 默认 | `"default"` | `0` |
| 轻度挑战 | `"light"` | `-2` |
| 有挑战 | `"hard"` | `+3` |
| 高难度 | `"brutal"` | `+5` |

**落点（零 DDL）**：
1. `theatre.Opening` 加**可选字段** `difficulty: Literal["default","light","hard","brutal"] = "default"`；
2. `freeze()` 写进 `scene["difficulty"]`；
3. `_tabletop_check()` 读 `scene.get("difficulty")` → 传给 `rules.load_rules(cards, difficulty=...)` 或 `resolve_check(..., dc_offset=...)`；
4. `play_session.payload["difficulty"]` 作为「会话级」持久值（`_new_payload` 加 `"difficulty": "default"`），前端由 `PlayHub`/`TheatreView` 传入 `Opening.difficulty`。

**零回归三条（Z11/Z12）**：
- `default` 下 `difficulty` 必须仍是 **12**、修正仍是 0；
- `/theatre` 的 `signature`：`if body.opening.difficulty == "default": opening_exclude["difficulty"] = True`（**照抄 `mode`/`continuity` 的既有先例**）；
- `secrets.randbelow(20)` 的调用点与次数**不动**。

**VC4 断言**：切档后 `scene["cast"]`（角色卡）与 `scene["place"]/["conflict"]` **文本不变**（查库断言），只有 `check.difficulty` 变。

### 3.6 验收（VC1–VC6）

| 判据 | 断言 |
| --- | --- |
| VC1 | `frontend/tests/vitest/playPanels.test.ts`：`StatPanel` 渲染 ≥2 条属性条，其值等于传入 `attributes` 的值（**不是前端算的**） |
| VC2 | `PlaceMap`：`nodes` 全量渲染；传入 `reachable=["A"]` 时其余节点 `disabled` 且有 `is-locked` 类；点被锁节点**不发 `go`** |
| VC3 | `check-result`：动画跑完后 `wrapper.text()` 仍含 `roll` 与 `difficulty` 的数字（不允许只做动画删数字） |
| VC4 | 后端测试：`default → hard` 后 `scene.cast` 逐字段相等、`check.difficulty` 从 12 变 15 |
| VC5 | 源码级：`TheatreView.vue` 不含 `读取卡片` + `推理行动` + `裁决后果` + `记账与续接` 四个字面量 |
| VC6 | 构造 3 层分支的 `history` → 树形渲染出 3 层；从存档点继续 → 新回合 `parent_id == checkpoint.turn_id` 且 `world_state` 不含存档点之后的变更（复用既有断言思路） |

---

## 4. U-D：后端文风 + 剧情结构

### 4.1 抒情 / 升华解耦（UD1）

#### 4.1.1 两条判据的**度量口径**（必须可算）

**A. `p_uplift`（既有，语义不动）** —— `ai_flavor_catalog.py:219` + `_UPLIFT_TAIL`（`:62-65`）：

```python
_UPLIFT_TAIL = re.compile(
    r"(这才是|这就是|正是|终究是|说到底|归根结底|不过是为了|从来不是|"
    r"的意义|的代价|的底色|的分量|最好的|最贵的)[^。！？]{0,14}$")
```
`metric=uplift_ratio`，`threshold=0.20`，**severity=high**，判据 = 段末句命中 `_UPLIFT_TAIL` 的段占比。**一行不改**。

**B. `p_lyric_close`（新，正向）** —— 进 `POSITIVE_RULES`，**不进 `RULES`**：

```python
# ai_flavor_catalog.py 追加（POSITIVE 段，放在 RULES 之后）
POSITIVE_RULES: tuple[Rule, ...] = (
    Rule("p_lyric_close", "意象式收束", "prose", SEVERITY_INFO, "lyric_close_ratio",
         threshold=0.30,
         hint="段落收在物件、动作或感官上，是正向的抒情承载；本项只计分，"
              "不触发重写。"),
)
SEVERITY_INFO = "info"           # 新增第三档：永不 enforced（enforced 只认 SEVERITY_HIGH）
```

**度量口径（可算）**：`_lyric_close_ratio(paras) -> (ratio, hits)`：
1. 对每个「可参与统计」的段（`len(p) >= 4`，与 `_uplift_stats` 同门槛）；
2. 取该段末句（`_sentences(para)[-1]`）；
3. **判定为「意象式收束」** 需同时满足：
   - **不含** 判断式模板：`_UPLIFT_TAIL` 不命中 **且** 不含 `_JUDGE_MARKERS`（新常量：`这才是|这就是|这正是|意味着|说明|表明|他终于明白|她终于明白|原来|从此|正因如此|由此可见|说到底|归根结底`）；
   - **落在实体上**：末句命中 `_CONCRETE_TAIL`（新常量，**视觉/听觉/触觉/动作**类）：
     ```python
     _CONCRETE_TAIL = re.compile(
         r"(水滴|雨|雪|风|光|影子|灯|烟|气味|味道|声|响|凉|热|烫|冷|酸|疼|"
         r"手|指|掌|肩|背|脚|步|门|窗|桌|碗|杯|纸|铁皮|木|石|布|茶|酒|饭|"
         r"走|停|坐|站|低|抬|握|按|摸|敲|推|拉|开|关|放下|收回|没说话|没说)[^\n]{0,6}$")
     ```
   - 或**留白式**（单句成段 且 字数 ≤ 12）；
4. `ratio = 命中段数 / 可参与统计的段数`；`count = hits`。

`severity=info` + 不在 `RULES` → ① 不进 `scan()["enforced"]`（构造保证）；② `locate()` 仍支持（`POSITIVE_RULES` 也走 `_locate_tokens`，treats as paragraph 级）；③ **不进 `/deslop-exemptions` 的候选清单**（`routers/deslop.py` 只读 `catalog.RULES`）。

**`scan()` 的兼容改动（最小）**：

```python
def scan(text, reference_texts=None, *, exempt=(), include_positive=True) -> dict:
    """... 既有行为不变 ...
    `positive`: [ {与 rules 同形状的条目} ] —— 来自 POSITIVE_RULES，**永不进 enforced**。
    缺省 include_positive=True 时，返回值多一个 `"positive"` 键（**只增不改**）。
    """
```

> `tests/test_ai_flavor_catalog.py:390` 断言 `len(report["rules"]) == len(RULES)` → 加 `"positive"` 键**不影响** `rules` 的长度 ✓。但 `tests/test_qa_core3_p1p2.py:57` 的 `assert report == catalog.scan(TEXT, exempt=())` 是自比 ✓，`:55` 的 `counts == GOLDEN_COUNTS` 只看 `report["rules"]` ✓（`positive` 不动它）。

#### 4.1.2 `prompts.py` 三处精确改写（old → new，逐字节）

| # | 行 | 旧文（逐字节） | 新文（逐字节） |
| --- | --- | --- | --- |
| 1 | `:955` | `"- 结尾落在温度上：一个动作或一句家常话收住，不写总结式抒情，也不留悬念钩子；\n"` | `"- 结尾落在温度上：一个动作或一句家常话收住，不写**总结式/判断式**抒情（「这才是…」「说到底…」），也不留悬念钩子；意象、物件、感官收束是鼓励的；\n"` |
| 2 | `:1547` | `"也不要用总结句、抒情句或「从此……」式收尾提前结束。"` | `"也不要用总结句、判断句或「从此……」式句子提前结束（写意象、动作、物件收尾不受此限）。"` |
| 3 | `:1635` | `"- 禁止段尾升华：不要在段落结尾习惯性地总结、拔高、抒情。\n"` | `"- 禁止段尾升华：不要在段落结尾**下判断、做总结**（「这才是真正的代价」「说到底」）。段落收在**具体的物件、动作或感官**上是可以的，那是抒情，不是升华。\n"` |

**必须同步的两处测试 delta（Z4）**：
1. `tests/test_qa_attack_ai_flavor_loop.py:1009-1012` 那条 `(new_frag, old_frag)` 的 `old_frag` 里含 `"也不要用总结句、抒情句或「从此……」式收尾提前结束。"` → 改成第 2 条的新文（因为折回链是「new → old」，old 侧现在应该是**改动前**的文本，即旧文；而 delta 表的 `new_frag` 侧是**当前**文本 → 需要把第 2 条的新文作为新 delta 登记，并同步那条既有 delta 的 `new_frag`）；
2. 在 `v24_deltas` 之后追加一组新 delta（第 1、2、3 条各一对），断言 `normalized == old_sys` **一字不改**。

> 三条都只在 `build_system_prompt` 的模板里（`:1635` 与 `:1547`），`:955` 在另一个模板（`warm`/`暖` 那块）—— 先确认 `:955` 是否在 `_REMINDERS_CASES` 覆盖的路径上，**若不在，只需登记 2 条 delta**（工程师跑一次 `test_e1` 即知）。

### 4.2 新增 4 个风格判据（UD2）→ `RULES` 35 → **39**

| id | metric | severity | 度量（**可算，纯规则**） | threshold | 定位 |
| --- | --- | --- | --- | --- | --- |
| `p_simile_type` | `simile_type_ratio` | mid | 细分比喻：**明喻** = 命中 `_SIMILE_MARKERS`（既有 `仿佛\|彷佛\|宛如\|犹如\|好似\|如同\|像`）；**隐喻** = `是/成了/变成 + 名词性喻体`（正则 `(?:是\|成了?\|变成了?)[^，。！？\n]{1,8}` 且在同类语境内）；**借喻** = `_SIMILE_MARKERS` 无「像」但出现 2 个以上喻体词（保守：只数 `_BORROWED_HEADS` 命中）。`value = 明喻数 / 比喻总数`（无比喻 → `0.0`）；`count = 明喻数` | `0.75` | **token**（明喻命中处） |
| `p_simile_word` | `simile_word_concentration` | mid | 统计 6 个比喻词（`如/像/仿佛/宛如/好似/如同`）各自频次 → 降序取前 2 之和 / 比喻词总数。`count = 比喻词总数` | `0.6` | **token**（前 2 个词的命中处） |
| `p_syllable_rhythm` | `clause_length_run` | mid | 按 `[，,、；;：。！？\n]` 切分句，取长度 2–4 的分句，求**最长等长连段**长度。`count = 该连段长度` | `5` | **不可定位**（全局连段统计） |
| `p_low_freq` | `hapax_ratio` | mid | 词块切分（**无分词器，纯规则**）：按 `[，,、；;：。！？\n…\s「」“”"]` 切，每块取 **2 字滑窗 bigram** 作为「词」（与 `ai_detection/cross_chapter.py:_bigrams` 同口径，全仓已有先例）；`Counter` 统计出现 1 次的 bigram 数 / bigram 总数。`count = 单现 bigram 数` | `0.03`（`lower_is_bad=True`） | **不可定位**（全局分布） |

**为什么 `p_low_freq` 用 bigram 而不是「分词」**：全仓**没有中文分词器**（无 jieba 依赖、无自研分词），引依赖会给 6374 口径加不确定因素。bigram 是仓库既有口径（`plot_state.novelty.char_bigrams`、`ai_detection/cross_chapter._bigrams`）→ **复用不新造**，且 `lower_is_bad` 的语义（单现比例过低 = 词太重复）用 bigram 依然成立。

**阈值全部标注「起点·需参考语料校准」**（docstring 写清），并**全部走既有 `conflict` 裁决**（`scan` 里 `reference_texts` 给参考侧 → 参考作者也这么写 ⇒ 不判）。这是 `_CONFLICT_RATIO` 哲学的延续，`scan()` **零改动**就能覆盖新规则（因为 `_measure` 按 `metric` 分发）。

**需要新增 `_measure` 分支 4 个 + `_exceeded` 支持 `lower_is_bad`（已有）**；`lower_is_bad` 的冲突判定（`scan:790-800`）已支持 → 复用。

#### 4.2.1 10 处硬编码断言的**新值**（Z2）

| 文件:行 | 旧 | 新 |
| --- | --- | --- |
| `tests/test_qa_core3_p1p2.py:45` `GOLDEN_COUNTS` | 10 个键 | **追加实测到的 4 个新键**（`p_simile_type`/`p_simile_word` 在 `TEXT` 上必为 0 不进字典；`p_syllable_rhythm`/`p_low_freq` 若 `count > 0` 必须**显式写值**）。**要求：先跑一次把 `{r["id"]: r["count"] for r in report["rules"] if r["count"]}` 打印出来，把新增键逐字写进 `GOLDEN_COUNTS`**，断言仍 `==` |
| `:53` / `:63` / `:82` / `:84` / `:490` | `== 35` | **`== 39`** |
| `:71`（豁免 p_dash） | `== 34` | **`== 38`** |
| `backend/tests/test_qa_core3_deslop.py:78` | `== 35` | **`== 39`** |
| `backend/tests/test_qa_core3_deslop.py:79` | `len([r for r in catalog.RULES if r.metric != "paragraph_cv"]) == 34` | 改成**显式不可定位集合**：`NON_LOCATABLE = {"paragraph_cv", "clause_length_run", "hapax_ratio"}` → `== 36`（39-3）。**必须改这个表达式**（它是「用 metric 名代理可定位性」，新增 2 个不可定位 metric 后代理失效） |
| `backend/tests/test_ai_flavor_catalog.py:286` | `UNLOCATABLE = {"p_para_cv"}` → `len(locatable) == 34` | 扩 `UNLOCATABLE = {"p_para_cv","p_syllable_rhythm","p_low_freq"}` → **`== 36`** |
| `backend/tests/test_qa_core3_deslop.py`（`MEGA` 工具文本） | — | **`MEGA` 必须补进明喻/重复比喻词的素材**，否则 `:78` 附近的「每条可定位规则在 MEGA 上非空」会红 |

> `backend/tests/test_ai_flavor_catalog.py:390`（`== len(RULES)`）是动态的，**不用改**。

### 4.3 `narrative_signals.py`（UD3，6 指标，纯函数）

```python
# backend/app/generation/narrative_signals.py（新文件）
"""叙事层信号：6 个可回归到文本证据的计数/比例。纯函数、零 LLM、零 DB。

治「句/段/节奏级信号看不出叙事层差异」——StoryScope 实测仅叙事特征即可
93.2% 分辨人/AI。本模块**不进 ai_flavor_catalog、不进 enforced、不触发重写**，
只作为 quality["narrative_signals"] 的报告。
"""

SIGNAL_KEYS = ("theme_statement", "subplot_count", "nonlinearity",
               "body_emotion_ratio", "moral_ambiguity", "fourth_wall")

def analyze(text: str, *, outline=None, threads=None,
            arc_checkpoints=None) -> dict:
    """返回 6 个键（全部数值型）+ `evidence`（每条信号的可定位证据，≤3 条）。"""
```

| 指标 | 口径（可算） | 返回 |
| --- | --- | --- |
| `theme_statement` | 主题明示句数：`_THEME_RE`（`(这说明\|这表明\|正因如此\|他终于明白\|她终于明白\|这个故事告诉我们|由此可见\|原来.*才是)` + 同句内有抽象名词 `_ABSTRACT_NOUNS`）的命中数 | `int` |
| `subplot_count` | 若 `outline` 提供 `threads`/支线定义：正文命中任一 `thread.clue`/`evidence` 的条数；无 `outline` → `0` | `int` |
| `nonlinearity` | 倒叙/时间跳转标记数：`_TIME_SHIFT_RE`（`(?:三年前\|半年前\|后来\|许多年后\|此前\|那时\|次日凌晨\|回忆里\|他想起)`）的命中数 / 句数 | `float` |
| `body_emotion_ratio` | 「生理反应 + 环境映射」句数 / 「情绪传达」句数（分母 = 命中 `_EMOTION_RE` 或 `_BODY_RE` 的句数） | `float` |
| `moral_ambiguity` | 需 `outline` 提供 `Choice{good,bad}` 标记（`arc_checkpoints` 里有 `cost` 非空的条数）→ 返回比例；无 outline → `0.0` | `float` |
| `fourth_wall` | 面向读者的第二人称（`你` 出现在**非对白**句中）的次数 | `int` |

**落点**：
- `engine.py`（`quality` 组装处，紧跟 `quality["ai_flavor_catalog"]`，现 `:9647` 之后）：`quality["narrative_signals"] = narrative_signals.analyze(text, outline=..., threads=..., arc_checkpoints=...)`（`try/except` 包裹，失败不拖垮生成）。
- `repetition.py:parse_quality`（`:1068-1073` 之后）追加透传键 `narrative_signals`（同款 `**({...} if isinstance(...) else {})`）。
- 前端 `types.ts` 的 `GenerationQuality` 加 `narrative_signals?: {...}`。

### 4.4 联动链落位（UD5 / UD6 / UD7，**至少 3 条**）

| 链 | 落点（文件:函数） | 数据流（可测） |
| --- | --- | --- |
| **L1** `catalog → deslop_guard` | 已落地 | 本轮**加**：`narrative_signals.analyze()` 的 `evidence`（`theme_statement` 的 span）→ `deslop_guard.flagged_sentences()` 的候选来源之一（`severity="mid"`，仅当 `theme_statement > 0`） |
| **L2** `style/narrative → prompts` | `style/narrative.py` + `prompts._narrative_block` | 蒸馏档案的「抒情习惯」进 `_narrative_block`（**data-driven，不硬编码禁令**）：`narrative.py` 产出 `lyric_habits: list[str]`（≤3 条），`prompts._narrative_block` 拼进块尾；**空列表 → 块逐字节不变** |
| **L3** `narrative_signals → quality_json → 下一轮` | `engine.py` 里 `_deslop_guard` 的 `lessons`（A12 已有注入通道） | `theme_statement > 0` → 把「删主题明示」作为一条 `hint` 加进 `deslop_guard._prompt` 的 `lessons` 之后（**不改 `_prompt` 签名**，拼进现有 `lessons` 文本） |
| **L4** `story_plan.threads → 正文` | `narrative_signals.analyze(..., arc_checkpoints=...)` + `engine.py` | 落 `quality["narrative_signals"]["unreached_checkpoints"]`（「应触达未触达」清单，章节号 + 一句话） |
| **L5** `play_world → 抒情素材` | `prompts._profile_block`（`:955` 附近同文件） | `writer_snapshot` 已带 `world_state`；`prompts` 注入「本场关键物件」块（≤5 个物件名）。**无 snapshot → 块为空串 → prompt 逐字节不变** |

> **只挑 3 条落地即可满足 GD4**；建议 **L1 + L3 + L5**（改动最小、全部有「空则逐字节不变」的退路）。L2/L4 有余力再做（标 P1）。

### 4.5 验收（VD1–VD6）

| 判据 | 断言 |
| --- | --- |
| VD1 | `backend/tests/test_ai_flavor_catalog.py` 追加：段尾是判断句（「这才是真正的代价。」）→ `p_uplift` count 计入；段尾是物件句（「雨水顺着瓦到檐角，一滴一滴敲在门前的铁皮上。」）→ `p_lyric_close` 的 `positive` 命中 ≥1 且 `p_uplift` **不**增 |
| VD2 | 同一文本：`scan(t)` 的 `p_simile_type.conflict is False`；`scan(t, reference_texts=[同样高明喻占比的参考文本])` 的 `p_simile_type.conflict is True` |
| VD3 | `narrative_signals.analyze(说教样本)` 返回 6 个键（全部 int/float）且 `theme_statement > 0`；空白文本返回 6 个 0（不抛） |
| VD4 | `parse_quality(json_with_narrative_signals)["narrative_signals"] == {...}`；无该键的老行 → 键**缺席**（不是 `None`） |
| VD5 | §4.2.1 的 10 处全部改成精确数字且通过（含 `GOLDEN_COUNTS` 的值是**实测写死**） |
| VD6 | 源码级：`catalog.RULES` 里**没有** `p_lyric_close`；`scan()["enforced"]` 的构造只遍历 `RULES`；行为级：`rewrite_reasons(含意象收束的文本)` **不含**它 |

---

## 5. U-E：大纲引擎 · 时间题材

### 5.1 六个 pydantic 模型（字段级，`generation/story_plan.py`）

PRD §6.3 的 schema **原样采用**，此处只补**必须写死的约束细节**（PRD 未给但实现要用）：

```python
# ── 常量（上限的单一真相源，PRD §6.4 全表）──────────────────────────
TIME_LAYER_MAX = 3                 # depth 0..3（Q2：3 层）
LOOP_ROUNDS_MAX = 12
LOOP_EXCLUSIVE_MAX = 6
TIME_EVENTS_MAX = 120
TIME_EVENT_EDGES_MAX = 4           # cause / effect 各自
TRICK_POINTS_MAX = 5
TRICK_FAIR_CLUES_MIN, TRICK_FAIR_CLUES_MAX = 2, 6
PLAN_JSON_CHARS_MAX = 160_000      # ⚠️ 标「待校准」（PRD 要求）
LOOP_LAYERS_MAX = 4                # list 的 max_length（PRD §6.3）
```

| 模型 | 字段（类型 / 约束） | 备注 |
| --- | --- | --- |
| `TimeModel` | `kind: Literal["fixed_loop","branching","overwrite","plastic"]`；`rules: list[TimeRule] = []`（max 8）；`rewinds: list[RewindKind] = []`（max 4） | `kind` **必须显式**（无默认）——PRD 要求「开篇选一种」 |
| `TimeRule` | `id: str`（`^r\d{1,3}$`）；`kind: Literal["carry","reset","anchor","cost","reachability"]`；`text: Line` | `id` **唯一**（`validate_limits` 查重） |
| `RewindKind` | `id: str`（`^w\d{1,2}$`）；`name: Line`；`reach: Literal["same_body_only","same_line_any","material","consciousness"]`；`cost: Line`；`precondition: Line` | `id` 唯一 |
| `LoopLayer` | `depth: int`（`strict, ge=0, le=3`）；`span_start: Chapter`；`span_end: Chapter`；`rounds: int`（`strict, ge=1, le=12`）；`entry: Literal["trigger","voluntary","death","timeout"]`；`exit: Literal["resolve","escape","collapse"]`；`carry: Literal["knowledge","memory","item","none"]`；`reset: list[Literal["knowledge","memory","item","relationship","scene","world"]] = []`；`exclusive: list[str] = []`（max 6） | `span_start <= span_end`（`validate_limits` 查） |
| `TimeEvent` | `id: str`（`^t\d{1,3}$`）；`chapter: Chapter`；`layer: int`（`strict, ge=0, le=3`）；`pass_no: int`（`strict, ge=1, le=12`）；`time_label: Line`；`kind: Literal["plant","echo","resolve","loop_enter","loop_exit","anchor","reveal"]`；`anchored: bool = False`；`cause: list[str] = []`（max 4）；`effect: list[str] = []`（max 4） | `id` 唯一 |
| `TrickPoint` | `id: str`（`^k\d{1,2}$`）；`kind: Literal["narrator_identity","dual_pov","time_displacement","unreliable","double_loop"]`；`plant: Chapter`；`reveal: Chapter`；`fair_clues: list[Line]`（`min 2, max 6`）；`reader_believed: Line`；`truth: Line`；`layer: int`（`strict, ge=0, le=3`） | `id` 唯一 |

**`Plan` 扩展（Q3 已批准，**必须带默认值**）**：

```python
class Plan(Architecture):
    characters: list[Character] = Field(min_length=1, max_length=60)
    relationships: list[Relationship] = Field(default_factory=list, max_length=180)
    threads: list[Thread] = Field(max_length=60)
    # ── U-E：时间结构（**全部带默认值** → 老大纲 JSON 反序列化不炸，UE7）──
    time_model: TimeModel | None = None
    loop_layers: list[LoopLayer] = Field(default_factory=list, max_length=4)
    time_events: list[TimeEvent] = Field(default_factory=list, max_length=120)
    trick_points: list[TrickPoint] = Field(default_factory=list, max_length=5)
```

**`PATCH_SECTIONS`（Z5，必须同时加）**：

```python
#: story-room「整理总纲」的 patch 口径。**不能**用 `Plan.model_fields`：
#: 时间结构字段只由 pipeline 的 `time` 阶段与 integrator 产出，不该要求
#: 模型在每次「整理总纲」都回 10 个 patch key。
PATCH_SECTIONS = ("overview", "volumes", "timeline", "characters",
                  "relationships", "threads")
```

`routers/story_plan.py:656` → `list(story.PATCH_SECTIONS)`。**`:688/:729/:894` 的 `changed` 遍历保持 `Plan.model_fields`**（新字段进 changed 是正确行为）。

### 5.2 `validate_limits(plan) -> list[LimitViolation]`（UE2）

```python
# backend/app/generation/story_plan.py（或新 generation/time_model.py —— 建议同文件，避免跨模块 import 环）
@dataclass(frozen=True)
class LimitViolation:
    code: str          # 稳定枚举，见下表
    path: str          # "loop_layers[1].rounds"
    limit: int
    actual: int
    message: str       # 人话

def validate_limits(plan: dict) -> list[LimitViolation]:
    """PRD §6.4 全表。超限**返回可读违规项**，绝不静默截断。"""
```

| `code` | 条件 |
| --- | --- |
| `too_many_loop_layers` | `len(loop_layers) > 4` |
| `layer_depth_out_of_range` | `depth` 不在 `0..3`，或 `depth` 不连续（须 `0..len-1`） |
| `rounds_over_limit` | 任一 `rounds > 12` |
| `exclusive_over_limit` | 任一 `len(exclusive) > 6` |
| `too_many_time_events` | `len(time_events) > 120` |
| `edges_over_limit` | 任一 `len(cause) > 4` 或 `len(effect) > 4` |
| `too_many_trick_points` | `len(trick_points) > 5` |
| `fair_clues_out_of_range` | `len(fair_clues) < 2` 或 `> 6`（schema 已挡，二次兜底） |
| `pass_no_over_limit` | 任一 `pass_no > 12` |
| `duplicate_id` | `time_events` / `time_rules` / `rewinds` / `trick_points` 各自 id 重复 |
| `bad_span` | `loop_layer.span_start > span_end` |
| `plan_json_too_large` | `len(json.dumps(plan, ensure_ascii=False)) > 160_000`（**待校准**） |
| `threads_over_limit` / `volumes_over_limit` / `characters_over_limit` | 复用既有 `Field(max_length=…)`，schema 已挡；此处只做统一出口（值分别 60 / 40 / 60） |
| `cause_dangling` | 见 C1（此处不重复，归 `time_consistency`） |

**14 项上限**（PRD §6.4 全表逐行落成 code，`VE3` 要求 5 类超限各返回对应 violation）。

### 5.3 `outline_qa/time_consistency.py`：C1–C14（UE3，纯函数）

```python
# backend/app/outline_qa/time_consistency.py（新文件）
"""时间题材大纲的 14 条可判定条件。纯函数、零 DB、零 LLM（VE6）。"""

#: 稳定违反码（VE2：不拼自然语言，前端可直接映射跳转）
CODES = (
    "dangling_ref", "layer_gap", "no_loop", "orphan_loop", "fixed_loop_without_tension",
    "model_conflict", "carry_reset_conflict", "reach_violation", "pass_identical",
    "unfair_trick", "no_deception", "contradiction",
    "unresolved_thread", "no_final_anchor", "loop_not_closed",
)

@dataclass(frozen=True)
class TimeViolation:
    code: str
    paths: tuple[str, ...]       # 定位（可多条）
    message: str                 # 人话

@dataclass(frozen=True)
class TimeGateResult:
    status: str                  # "pass" | "block" | "skipped"
    violations: tuple[TimeViolation, ...]
    checks: dict                 # 逐条的 {"ok": bool, "n": int}
    def to_dict(self) -> dict

def time_gate(plan: dict | None) -> TimeGateResult:
    """plan 无 `time_model`（core3 时期的大纲）→ `status="skipped"`，**不是 fail**（UE7/VE4）。"""
```

**逐条「怎么判」（每条都要有正例 + 反例，VE1）**

| # | 条件 | 判定式（可直接编码） | code |
| --- | --- | --- | --- |
| **C1** | 引用完整性 | 令 `ids = {e.id for e in time_events}`；对每个 `e` 的 `cause ∪ effect`，`ref ∉ ids` → 违规（`paths = ("time_events[i].cause",)`） | `dangling_ref` |
| **C2** | 层连通 | 令 `d = max((e.layer for e in time_events), default=-1)`；要求 `sorted({e.layer}) == list(range(d+1))` **且** `d == len(loop_layers) - 1`（`loop_layers` 为空时 `d == -1` 即无 `time_events`） | `layer_gap` |
| **C3** | 环的存在与归属 | 建有向图 `cause → e.id`（每条 `cause` 指向前驱，边 `pred → e.id`）；用「三色 DFS」找**所有**简单环；① 一个环都没有 → `no_loop`；② 存在环且**每个**环既不包含 `kind == "reveal"` 的节点、**也没有**被任何 `TrickPoint`（`layer` 相同且 `plant <= 环上最大章 <= reveal`）认领 → `orphan_loop` | `no_loop` / `orphan_loop` |
| **C4** | `fixed_loop` 下的无效企图 | 仅当 `time_model.kind == "fixed_loop"`：对每个 `anchored=True and kind=="anchor"` 的事件 `a`，要求存在 ≥1 个 `kind` 非 `anchor`/`anchored=False` 的事件 `e`，满足 `e.chapter <= a.chapter`、`a.id in e.effect`、且 `e.failed_attempt is True`（**需在 `TimeEvent` 加可选字段** `failed_attempt: bool = False` ← **PRD schema 未给，但 C4 的判定式需要它**；见 §8-U1） | `fixed_loop_without_tension` |
| **C5** | 模型唯一 | 只有一处 `time_model.kind`（Schema 保证唯一）。检查**禁用组合**：`fixed_loop` ⇒ 不允许存在「成功改写历史」的 resolve——判据：存在 `kind=="resolve"` 的 `TimeEvent` 且其 `cause` 链上有 `kind=="loop_enter"` 且该事件 `anchored=False` 且 `echo_points`/thread 的 `answer` 文本含「改写/改变了过去」→ 简化判据：**`fixed_loop` 下不允许 `loop_layers[i].exit == "escape"`** | `model_conflict` |
| **C6** | carry/reset 不相交 | 对每个 `LoopLayer`：`carry != "none"` 且 `carry in reset` → 违规 | `carry_reset_conflict` |
| **C7** | 可达性 | 若存在 `RewindKind.reach == "same_body_only"`：**不得**存在 `time_events` 的 `chapter` **早于**最小 `character.debut`（回到角色尚未存在之前）；否则违规 | `reach_violation` |
| **C8** | 每轮必须不同 | 对每个 `layer`，按 `pass_no` 排序后，相邻 `(time_label, kind)` 组合完全相同 → 违规 | `pass_identical` |
| **C9** | 公平线索 | 每个 `TrickPoint`：`plant < reveal`；`len(fair_clues) >= 2`；每条 `fair_clues` 的文本能在 `timeline` 的 `[plant, reveal]` 章区间条目的 `event` 文本里找到（子串命中） | `unfair_trick` |
| **C10** | 信息差真实存在 | 每个 `TrickPoint`：`reader_believed.strip() != truth.strip()`（且都非空） | `no_deception` |
| **C11** | 伏笔可回收 | 交叉比对：对每个 `TrickPoint`，若存在 `Thread` 满足 `thread.question` 与 `trick.truth` 共享 ≥8 字连续子串 **且** `thread.answer` 与之**语义相反**（保守：`thread.answer` 含 `trick.truth` 的否定标记 `不是/并非/没有`）→ 违规 | `contradiction` |
| **C12** | 伏笔全回收 | 令 `last = volumes[-1].end`；所有 `thread.resolve <= last`；且**至少一条** `thread.resolve` 落在末卷（`resolve > volumes[-2].end`，单卷时即末章） | `unresolved_thread` |
| **C13** | 收束事件在末章 | 存在 `TimeEvent` 满足 `kind=="anchor" and anchored and chapter == last` | `no_final_anchor` |
| **C14** | 闭环在末章闭合 | 末章（`chapter == last`）存在 ≥1 个 `kind in ("reveal","loop_exit")` 的 `TimeEvent`；**且** C3 找到的环中至少有一个的**最大章号节点**在末章 | `loop_not_closed` |

**C1–C14 的边界（务必写进 docstring）**：
- 全部 `time_events` 为空 → C1/C2/C3 分别报 `no_loop` / 不报 / `no_loop`；`time_gate` 仍以 `block` 返回（有 time_model 却没事件 = 空心结构）；
- 任何一条违反 → `status="block"`（不是 `warn`）——因为都是「逻辑洞」而非风格问题；
- 只读 `plan` dict，**不读 DB / 不调模型**（VE6）。

### 5.4 `gate.py` 接入（UE4）

```python
# backend/app/outline_qa/gate.py::evaluate_gate（新增可选入参，零回归）
def evaluate_gate(outline, timeline, characters, *, prefix_outline=None, threshold=0.4,
                  ..., plan: dict | None = None) -> GateResult:
```

- `plan is None` → **完全走原路径**（`tests/test_outline_qa_gate.py` 等 10 个测试零影响）。
- `plan` 给了 → 调 `time_gate(plan)`：
  - `status == "skipped"`（老 Plan）→ `checks["time"] = {"status": "skipped"}`，**不进 blocking / warnings**（UE7/VE4）；
  - `status == "pass"` → `checks["time"] = {"status": "pass", "checks": ...}`；
  - `status == "block"` → `checks["time"] = {...}` + 对每条 violation `blocking.append(f"[{code}] {message}")`，并把 `result.status` 降为 `"block"`（`GateResult.status` 的合成规则：存在 blocking ⇒ block）。
- **调用方**：`routers/outline_qa.py:197 run_qa_gate` 传 `plan=(story_plan.active_row(db, pid).payload.get("plan") if ... else None)`（`story_plan.active_row` 已存在）。
- **不阻断提案态**（PRD §6.5）→ 提案的 accept 路径**不调** `time_gate`（提案只有 volumes，没有时间结构）。

### 5.5 `validate_limits` 的调用点（不静默截断）

| 调用点 | 行为 |
| --- | --- |
| `story_plan_pipeline.run()` 的 `time` 阶段 `parse` 里 | `validate_limits` 有违规 → 抛 `PlanningError`（带前 3 条 message）→ 既有重试机制（`_call(attempts=3)`）重来 |
| `run()` 的 `integrated` 阶段（`_merge_plan_patch` 之后） | 同上 |
| `time_gate` 的 `checks` | 顺带把 `validate_limits` 结果塞进 `checks["limits"]`（只报告） |

**绝不截断**：任何一处都不得 `[:120]` 式裁剪后继续。

### 5.6 pipeline 衔接（UE5 + Z6 + Z7 + Z8）

```python
# agents/story_plan_pipeline.py
class TimeStructure(StrictRequest):        # 新，与含 time 字段的 artifact 同形
    time_model: story.TimeModel | None = None
    loop_layers: list[story.LoopLayer] = Field(default_factory=list)
    time_events: list[story.TimeEvent] = Field(default_factory=list)
    trick_points: list[story.TrickPoint] = Field(default_factory=list)

_TIME_KEYS = ("time_model", "loop_layers", "time_events", "trick_points")

_TIME = """你是时间结构 Agent。只产出时间理论、循环层、时间节点与诡计揭示点，
不重写人物、关系、伏笔与分卷。输出 JSON：{"time_model": {...}, "loop_layers": [...],
"time_events": [...], "trick_points": [...]}。
（prompt 里必须带上 §6.4 的上限表原文：层数≤3、每层 rounds≤12、exclusive≤6、
 time_events≤120、每事件入/出边≤4、trick_points≤5、fair_clues 2–6、pass_no 1–12。）
硬约束：所有 cause/effect 只能引用 time_events 里已有的 id；layer 从 0 连续；
kind=fixed_loop 时至少要有一个「注定失败的企图」；每个诡计点 plant<reveal 且
fair_clues 至少 2 条且落在 [plant, reveal] 区间；末章必须有 anchored 的 anchor 事件
与至少一个 reveal/loop_exit 事件。"""
```

**`run()` 的 5 处改动**（逐行列位）：

| # | 位置 | 改动 |
| --- | --- | --- |
| 1 | `:991-994` `schemas` 字典 | 加 `"time": TimeStructure`；并把校验循环改成**只校验时间形状合法的**（Z6）：<br>`if role in artifacts:` → 对 `role=="time"` 先 `if set(artifacts["time"]) & set(_TIME_KEYS)` 才 `TimeStructure.model_validate`，否则 `artifacts.pop("time", None)` |
| 2 | `threads` 阶段之后 | 新增 `time` 阶段块（`if "time" not in artifacts:` → `checkpoint("时间结构 Agent 正在设计…", dict(artifacts))` → `artifacts["time"] = _phase(provider, {**base, "全书骨架":..., "人物卡":..., "人物关系":..., "伏笔":...}, "time")`） |
| 3 | `:1013-1022` 装配 `plan` | **防御式合并**（Z6）：<br>`time_fields = {k: v for k, v in (artifacts.get("time") or {}).items() if k in _TIME_KEYS}` → `story.Plan.model_validate({**arch, **chars, **rels, **threads, **time_fields})`。<br>（`artifacts["time"] == {"findings": []}` 时 `time_fields == {}` → **`tests/test_story_plan_pipeline.py` 一行不改**） |
| 4 | `:151-157` `_REVIEWERS` | 加 `"time_review"`（prompt：只查 C1–C14，返回证据型 findings）；`:1039-1043` 的标签字典补 `"time_review"` key（Z7） |
| 5 | `:64` `Finding.area` | Literal 加 `"time"`（Z8） |

**`_phase` 的 `specs` 字典**（`:308-313`）加 `"time": (_TIME, TimeStructure)`。
**resume 路径**：`schemas` 的 `"time"` 校验（改动 1）保证续跑不会重复调 `time` 阶段。

**`_ARCHITECT` prompt（UE8）**：`_ARCHITECT`（`:113-118`）末尾加一句
`若题材涉及时间，只在 answer 里留出 time_model.kind 的候选方向，不要写循环层、时间节点或诡计细节（那些由时间结构 Agent 负责）。`

**`outline_proposal` 提案态**：`ProposalOverview` **不动**（PRD §6.6「不新增必填字段」）；只在 `SYSTEM` 末尾加一句「若涉及时间题材，在 answer 里先声明 time_model.kind 候选」。

**阶段数**：8 → **10**（`time` + `time_review`）。**不设上限**（用户明确），但**每个阶段都必须 `checkpoint`**（断点续跑）。

### 5.7 验收（VE1–VE6）

| 判据 | 断言 |
| --- | --- |
| VE1 | `tests/test_time_consistency.py`：14 条 × (正例通过 + 反例命中对应 code) 共 28 个 case |
| VE2 | `set(v.code for v in ...) <= set(time_consistency.CODES)`（稳定枚举，不含中文） |
| VE3 | `loop_layers=4` / `rounds=13` / `trick_points=6` / `time_events=121` / `cause=5` → `validate_limits` 各返回 1 条对应 code（共 5 条） |
| VE4 | `time_gate({"overview":..., "volumes":..., "timeline":...})`（无 `time_model`）→ `status == "skipped"`、`violations == ()`；且 `evaluate_gate(..., plan=该 dict)` 的 `status` 与不传 `plan` **相同** |
| VE5 | 构造 3 层循环 / 8 事件 / 2 诡计点 / 3 伏笔的样本 → `time_gate().status == "pass"` 且 `validate_limits == []` |
| VE6 | 源码级：`time_consistency.py` 不含 `import` 到 db/provider/llm（`grep -n "sqlalchemy\|provider\|llm"` 为空） |
| 附加 | `tests/test_story_plan_pipeline.py` **全绿且一行未改**（Z6 的防御式合并生效） |

---

## 6. 任务列表（`T6.1`…`T6.9`，有序；**只在 T6.9 跑一次全量门禁**）

| 任务 | 需求 | 文件（相对 `backend/app` 或 `frontend/src`） | 依赖 | 验收（可执行） | 规模 |
| --- | --- | --- | --- | --- | --- |
| **T6.1 文风：抒情解耦 + 4 判据 + 叙事信号** | UD1–UD4 | `generation/ai_flavor_catalog.py`（`POSITIVE_RULES` / `SEVERITY_INFO` / 4 条新 Rule / 4 个 `_measure` 分支 / `scan(include_positive=)` / `locate` 支持）、`generation/deslop_guard.py`（L1 的 `theme_statement` 候选）、`generation/narrative_signals.py`（**新**）、`generation/prompts.py`（`:955/:1547/:1635` 三处）、`generation/repetition.py`（`parse_quality` 透传）、`generation/engine.py`（`quality["narrative_signals"]`）、`frontend/src/api/types.ts`（`narrative_signals` 类型）、测试：`tests/test_narrative_signals.py`（新）、`backend/tests/test_ai_flavor_catalog.py`（改 1 处+追加）、`tests/test_qa_core3_p1p2.py`（**改 7 处**，§4.2.1）、`backend/tests/test_qa_core3_deslop.py`（改 2 处 + `MEGA` 补素材）、`tests/test_qa_attack_ai_flavor_loop.py`（登记 delta，Z4） | — | ① `len(catalog.RULES) == 39` 且 `p_lyric_close` **不在** `RULES`；② VD1/VD2/VD3/VD4/VD6 逐条；③ `test_e1` 的 `normalized == old_sys` 仍成立（**未放宽**）；④ `GOLDEN_COUNTS` 是**实测写死**的精确值；⑤ 缺省 `scan(TEXT)` 与「只多一个 `positive` 键」以外逐字节相同 | +420 / +260 / 测试共改 10 处 |
| **T6.2 可观测：exec_event 协议 + 心跳 + 删占位** | UA1–UA3, UA6 | `routers/assistant.py`（`_ExecPhase` / `_iter_with_heartbeat` / 11 个发射点 / **删 `:2662-2665` 占位** / `:1512-1518` 补全字段）、`tests/test_assistant_exec_events.py`（**新**） | — | ① VA1 源码断言（后端不含「模型正在选择只读工具」「进行中」）；② VA2/VA3/VA4/VA5/VA7；③ `steps` 事件**仍照发**（老前端与既有 SSE 测试零影响） | +300 / +200 |
| **T6.3 前端基础：动效 token + proceduralArt + StateView** | UB1–UB4 | `style/tokens.css`（7 个 token）、`style/base.css`（`prefers-reduced-motion` 兜底）、`utils/proceduralArt.ts`（**新**）、`components/StateView.vue`（**新**）、`tests/vitest/proceduralArt.test.ts`（新）、`tests/vitest/stateView.test.ts`（新） | — | ① VB1（同 seed 逐字节等）、VB2、VB3、VB4、VB5；② `vue-tsc --noEmit` 0 错 | +260 / +180 |
| **T6.4 前端可观测：L1 活动条 + L2 步骤 + 删字符串匹配** | UA4, UA5, UA7, UA8, UA10 | `components/ExecActivity.vue`（**新**）、`views/AssistantWorkspace.vue`（`:955-966` / **删 `:2689-2694` 的 `==="进行中"`** / `:5049-5054` 改 `v-if` / 挂载组件）、`api/client.ts`（`assistantChatStream` 加 `onExec`）、`api/types.ts`（`ExecEvent`/`ExecStep`/`ExecPhase`）、`tests/vitest/execActivity.test.ts`（新） | T6.2, T6.3 | ① VA1 前端源码断言；② VA5 去重（乱序+重复注入）；③ VA6 denied 留在原位且无 danger 色；④ 三层收敛（默认一行 → 展开步骤 → 单步 Pretty/JSON） | +300 / +120 |
| **T6.5 前端文游：数值/物品/节点图/检定动效/删静态流程条** | UC1–UC6 | `components/play/StatPanel.vue`（新）、`components/play/ItemGrid.vue`（新）、`components/play/PlaceMap.vue`（新）、`views/TheatreView.vue`（`:638-639` 检定动效 / **删 `:471-475`** 改读 `round.progress` / `:692-708` 换成 `PlaceMap` / 挂 StatPanel+ItemGrid）、`api/theatre.ts`（必要类型）、`tests/vitest/playPanels.test.ts`（新） | T6.3, T6.8 | ① VC1/VC2/VC3/VC5 逐条；② 无 `places` 时 `PlaceMap` 整段不渲染（不回归 B16 的 `places-panel` 语义） | +420 / +200 |
| **T6.6 后端只读暴露：preview_check + 难度档 + round.progress** | UC7(后端), UC8(后端), UA9(后端) | `generation/rulesets/tabletop.py`（`_dc_and_modifier` 抽共用 + `preview_check` + DC 偏移入参）、`generation/theatre.py`（`Opening.difficulty` / `freeze()` 写 `scene["difficulty"]` / `_tabletop_check` 读档 / `advance()` 返回 `progress` / 4 段打点）、`routers/theatre.py`（**`difficulty=="default"` 进 `opening_exclude`**，Z11 / 新 `POST /theatre/{tid}/preview-check`）、`routers/play.py`（`_new_payload` 加 `difficulty`）、测试：`tests/test_rulesets_tabletop.py`（追加）、`tests/test_theatre.py`（**只追加**） | — | ① `resolve_check` 外部行为逐字节不变；② `preview_check` 公式（`need` / `probability` / `risk`）单测；③ **Z12**：`default` 下 `difficulty==12`、`randbelow(20)` 仍恰好一次；④ VC4：`default→hard` 后 cast/place 文本不变、`check.difficulty` 12→15；⑤ `round.progress` 落库且 4 段 `ms` 为非负整数 | +220 / +140 |
| **T6.7 时间结构：模型 + 上限 + C1–C14** | UE1–UE4, UE7 | `generation/story_plan.py`（6 模型 + `Plan` 4 字段默认值 + `PATCH_SECTIONS` + 8 个常量 + `LimitViolation` + `validate_limits`）、`outline_qa/time_consistency.py`（**新**，C1–C14 + `time_gate`）、`outline_qa/gate.py`（`evaluate_gate(..., plan=None)` 接入）、`routers/story_plan.py`（`:656` 改用 `PATCH_SECTIONS`；`run_qa_gate` 传 `plan`）、`routers/outline_qa.py`（传 `plan`）、`tests/test_time_consistency.py`（**新**） | — | ① VE1（28 case）/VE2/VE3/VE4/VE5/VE6；② `tests/test_story_plan.py` 全绿（`PATCH_SECTIONS` 生效）；③ `tests/test_outline_qa_*.py`（10 个）全绿（`plan=None` 走原路径） | +380 / +300 |
| **T6.8 时间结构：pipeline `time` + `time_review`** | UE5, UE8 | `agents/story_plan_pipeline.py`（`TimeStructure` / `_TIME` prompt（含上限表原文）/ `_REVIEWERS["time_review"]` / 标签字典补 key / `Finding.area` 加 `"time"` / `_phase` specs / `run()` 5 处改动（**含 Z6 防御式合并**）/ `_ARCHITECT` 加一句）、`generation/outline_proposal.py`（`SYSTEM` 加一句，不动 schema）、`tests/test_story_plan_pipeline.py`（追加 1 个「time 阶段存在 + 不重复调用」的 case，**既有 case 不改**） | T6.7 | ① `tests/test_story_plan_pipeline.py` **既有 case 一行未改且全绿**（Z6）；② 新增 case：`artifacts["time"]` 有 4 键时被合进 `plan`；③ resume 时不重复调 `time`（`provider` 调用计数） | +200 / +120 |
| **T6.9 全量门禁 + 零 DDL** | — | — | T6.1–T6.8 | ① XML 读数 `tests=6374+ failures=0 errors=0 skipped=2`（注明 HEAD）；② `git diff --stat backend/app/models.py backend/app/db.py` **为空**；③ `vue-tsc --noEmit` 0 错 + `vitest` 全绿 + `vite build` 成功（`dist` 用完即删）；④ 不 push | — |

### 6.1 并行窗口与文件冲突

```mermaid
graph TD
    T61["T6.1 文风 UD1-UD4"] --> T69["T6.9 全量门禁"]
    T62["T6.2 exec_event UA1-3,6"] --> T64["T6.4 前端可观测 UA4-8,10"]
    T63["T6.3 前端基础 UB1-4"] --> T64
    T63 --> T65["T6.5 前端文游 UC1-6"]
    T66["T6.6 只读暴露 UC7/8 + UA9"] --> T65
    T67["T6.7 时间模型+上限+C1-C14"] --> T68["T6.8 pipeline time+time_review"]
    T64 --> T69
    T65 --> T69
    T68 --> T69
```

| 可并行 | 说明 |
| --- | --- |
| **T6.1 ∥ T6.2 ∥ T6.7 ∥ T6.3 ∥ T6.6** | 五条互不重叠：`ai_flavor_catalog/prompts/repetition/engine` · `routers/assistant.py` · `story_plan.py + outline_qa/` · `style/ + utils/proceduralArt` · `rulesets/tabletop + theatre.py + routers/theatre.py` |
| **T6.4** 等 T6.2 + T6.3 | 前端 SSE 消费 + 动效 token |
| **T6.5** 等 T6.3 + T6.6 | 文游组件依赖 `proceduralArt` 与后端 `preview_check`/`progress` |
| **T6.8** 等 T6.7 | 同一份 `Plan` 模型 |

**文件冲突（不能并行）**：
- **T6.1 与 T6.7 都改 `generation/story_plan.py`？** T6.1 **不改** `story_plan.py` ✓（只在 `prompts.py`/`catalog`/`narrative_signals`）。
- **T6.1 与 T6.6 都改 `engine.py`？** T6.6 **不改** `engine.py` ✓。
- **T6.7 与 T6.8 都改 `routers/story_plan.py`？** T6.8 **不改** router（只改 pipeline）✓。
- **真正冲突：T6.2 与 T6.4 都改 `routers/assistant.py` 的 SSE 消费？** T6.4 只改前端 `client.ts`/`AssistantWorkspace.vue`，不改后端 ✓。
- **T6.4 与 T6.5 都改 `api/types.ts`** → 分属不同线但同文件，**建议 T6.4 先合入再开 T6.5**（或约好各加自己的 interface 段）。

### 6.2 三条硬风险

| 风险 | 落位 | 说明 |
| --- | --- | --- |
| **黄金基线与口径数字（Z2/Z4）** | T6.1 | 10 处硬编码断言（§4.2.1）+ `test_e1` 的逐字节折回表。**任何一处漏改 → 收口时必红**，且这类红很难一眼看出根因。要求：T6.1 自测时**先跑** `pytest tests/test_qa_core3_p1p2.py tests/test_qa_attack_ai_flavor_loop.py backend/tests/test_ai_flavor_catalog.py backend/tests/test_qa_core3_deslop.py -q` |
| **`Plan` 扩字段的两条隐蔽破坏面（Z5/Z6）** | T6.7 + T6.8 | ① `PATCH_SECTIONS` 不改 → story-room 全线红；② `run()` 不做防御式合并 → pipeline 测试全红。**两者的解都在「不要让它自动带上新字段」** |
| **`exec_event` 的同步生成器 vs 500ms 心跳（Z10）+ 三处 `steps` 出口（Z9）** | T6.2 + T6.4 | 线程+队列方案必须能把 provider 异常送回主线程（否则异常被吞成静默空轮）；删占位要三处联动，否则前端死代码 + VA1 红 |

---

## 7. 共享知识（跨文件唯一口径）

### 7.1 新 JSON 键

| 键 | 位置 | 类型 | 说明 |
| --- | --- | --- | --- |
| `positive` | `catalog.scan()` 出参 | `list[dict]` | 来自 `POSITIVE_RULES`（含 `p_lyric_close`），**结构同 `rules` 的条目**，**永不进 `enforced`** |
| `narrative_signals` | `quality` / `parse_quality()` | `dict` | 6 个数值键 + `evidence`；老行**键缺席** |
| `theme_statement` / `subplot_count` / `nonlinearity` / `body_emotion_ratio` / `moral_ambiguity` / `fourth_wall` | `quality["narrative_signals"]` | `int`/`float` | 6 个信号名（PRD §5.3 原名） |
| `unreached_checkpoints` | `quality["narrative_signals"]` | `list[dict]` | L4：`[{chapter, checkpoint, reason}]` |
| `difficulty` | `play_session.payload` / `scene` | `"default"\|"light"\|"hard"\|"brutal"` | 会话级难度档 |
| `progress` | `theatre_turn.payload["round"]` | `list[dict]` | 4 段真实进度（`step/key/label/ok/ms/count?`） |
| `failed_attempt` | `story_plan.TimeEvent` | `bool` | C4 的判定式需要（**PRD schema 未给，见 §8-U1**） |
| `time_model` / `loop_layers` / `time_events` / `trick_points` | `Plan` / `artifacts["time"]` | 见 §5.1 | 时间结构（**全部带默认值**） |
| `checks["time"]` | `GateResult.checks` | `{status, checks}` | `pass`/`block`/`skipped` |

### 7.2 SSE 事件名

| 事件 | 状态 | 说明 |
| --- | --- | --- |
| `exec_event` | **新增** | §1.2；与 `steps` **并存**（Q5） |
| `steps` / `meta` / `delta` / `done` / `error` | 既有，**形状不变** | 只允许**加**字段（`steps` 不加） |
| `phase` 枚举 | `queued\|retrieving\|thinking\|tool\|writing\|finalizing\|done\|error\|needs_human` | 顺序即合法转移的先后（允许 `tool→thinking` 回环） |
| `status` 枚举 | `started\|ok\|failed\|denied\|cached\|skipped\|""` | `denied` **不是错误**（不得用 danger 色） |

### 7.3 TS 类型名（`frontend/src/api/types.ts` / `api/theatre.ts`，不新增类型文件）

```ts
// types.ts
export type ExecPhase = "queued"|"retrieving"|"thinking"|"tool"|"writing"
  |"finalizing"|"done"|"error"|"needs_human";
export interface ExecStep { step: number; seq: number; name: string; status: string;
  latency_ms: number; cached: boolean; args_preview: string; message?: string }
export interface ExecEvent { seq: number; phase: ExecPhase; status?: string;
  at_ms: number; tool?: ExecStep; thinking?: { chars: number; elapsed_ms: number };
  message?: string }
export interface NarrativeSignals { theme_statement: number; subplot_count: number;
  nonlinearity: number; body_emotion_ratio: number; moral_ambiguity: number;
  fourth_wall: number; unreached_checkpoints?: { chapter: number; checkpoint: string; reason: string }[] }
// theatre.ts
export type PlayDifficulty = "default"|"light"|"hard"|"brutal";
export interface RoundProgressStep { step: number; key: string; label: string; ok: boolean; ms: number; count?: number }
export interface CheckPreview { difficulty: number; modifier: number; need: number; probability: number; risk: "low"|"mid"|"high" }
```

`GenerationQuality` 加 `positive?: ...` / `narrative_signals?: NarrativeSignals`；`Round` 加 `progress?: RoundProgressStep[]`。

### 7.4 CSS 变量名（`style/tokens.css`）

`--dur-1`(90ms) / `--dur-2`(180ms) / `--dur-3`(320ms) / `--dur-4`(700ms) /
`--ease-standard` / `--ease-out` / `--ease-in`（值见 §2.2）。

**约定**：新动效**只允许** `transform` / `opacity`；**必须**落在 `prefers-reduced-motion` 兜底内；**必须**引用上面的 token（不写裸 ms）。

### 7.5 新增 HTTP 端点（**只有 1 个**，其余走既有响应加键）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/projects/{pid}/theatre/{tid}/preview-check` | 只读，body `{actor, attribute?, skill?}` → `CheckPreview`（UC7） |

**不新增**：`/api/runs` 类执行日志端点（PRD §2.6 明确不做）、时间结构端点（走既有 `story-room`/`outline_qa`）。

### 7.6 错误码与枚举

| 类 | 值 |
| --- | --- |
| `LimitViolation.code` | 14 个稳定 code（§5.2 表） |
| `time_consistency.CODES` | 15 个稳定 code（§5.3 表，`dangling_ref` 起） |
| `p_lyric_close` 所在严重度 | `SEVERITY_INFO = "info"`（第三档，**永不 enforced**） |
| 不可定位 metric | `NON_LOCATABLE_METRICS = {"paragraph_cv", "clause_length_run", "hapax_ratio"}` → 39 - 3 = **36 条可定位** |

### 7.7 测试纪律（沿用 + 本轮新增两条）

| 类别 | 要求 |
| --- | --- |
| **口径数字必须精确写死**（本轮新增） | 规则数/可定位数一律 `== 39` / `== 36` / `== 38` / `== 39`（**不许写 `len(RULES)`、不许 skip**）；`GOLDEN_COUNTS` 必须是实测写死的字典 |
| **逐字节黄金基线要登记 delta**（本轮新增） | 改 `prompts.py` 措辞必须同时登记 fold-back delta（Z4），断言保持 `normalized == old_sys` |
| 双向测试（沿用） | 新判据 / 时间条件 / 难度档 / 心跳全部要「达标 + 不达标」两侧 |
| 源码级断言（沿用） | VA1（无静态占位字面量）、VC5（无静态流程条字面量）、VD6（`RULES` 无 `p_lyric_close`）、VE6（`time_consistency` 不 import db/llm） |
| 门禁（沿用） | **只跑一次**（T6.9）；`PYTEST_DEBUG_TEMPROOT=<全新空目录>` + `--junitxml`；只从 XML 读 `tests/failures/errors/skipped` |

---

## 8. 待明确事项（3 项，均给出判断）

| # | 事项 | 我的判断 | 理由 | 需谁 |
| --- | --- | --- | --- | --- |
| **U1** | **C4 需要 `TimeEvent.failed_attempt: bool = False`，但 PRD §6.3 的 schema 没给这个字段** | **加上**（可选、默认 `False`） | C4 的判定式（PRD §6.5）明写「该事件**注定失败**（显式标 `failed_attempt=True`）」。没有这个字段，C4 无法判定；加可选字段零迁移风险（`Plan` 已允许扩字段，Q3 已批准） | ✅ **team-lead 已批准**（PRD §6.3 的 TimeEvent 已补 `failed_attempt: bool = False`） |
| **U2** | `p_lyric_close` 的 `severity="info"` 是**新一档**严重度 | **加 `SEVERITY_INFO = "info"`，并放进独立 `POSITIVE_RULES`** | 只加一档 + 不进 `RULES` ⇒ 规则数恰好 39（与 team-lead 给的口径一致）+ VD6 在构造上成立 + 不能被豁免。**副作用**：`catalog.RULES` 与 `scan()["rules"]` 都不含它，所以「35 条一条不少」类断言的语义变成「39 条一条不少」，正向指标单列 `scan()["positive"]` | ✅ **team-lead 已批准**（规则数口径 = 39；`p_lyric_close` 走 `POSITIVE_RULES`，不进 `RULES`） |
| **U3** | `p_low_freq` / `p_syllable_rhythm` 是**全局统计量**，`locate()` 返回 `[]`（与 `p_para_cv` 同类） | **接受**，并把这 2 条加入 `UNLOCATABLE` / `NON_LOCATABLE_METRICS` | 单现词比例与「最长等长连段」都不存在「命中处」。若硬造一个 span（比如「第一个单现词的位置」）是伪定位，会污染 `deslop_guard` 的标记句。代价：两处既有断言的可定位数字从 34 → 36 | 记录即可 |
| **U4**（补） | `PLAN_JSON_CHARS_MAX = 160_000` 是 PRD 自标「待校准」的值 | **先按 160_000 落地**，并把它写进 `validate_limits` 的**唯一一处常量**，便于后续调 | PRD 已明说该值需与现有 `Plan` 实测体量对账；先落地可测，比挂空更安全（超限只报 violation，不截断） | 记录即可 |
| **U5**（补） | `time` 阶段是否**无条件**跑（非时间题材也要多 2 次互相调用）？ | **无条件跑**（PRD §6.6 未设条件；「不限制 subagent 派发数量」） | 加条件开关会引入「题材判断」这一层新的不确定性（谁判断？），且 PRD 把 `time` 列为一等阶段。代价：非时间题材也产出 `time_model=null`（`time_gate` → `skipped`） | 记录即可 |
| **U6**（补） | `vite build` 的 `dist` 产物 | **用完即删**（`rm -rf frontend/dist`），不进 git | team-lead 要求「`dist` 用完即删」；`.gitignore` 也应有 `dist/`（工程师随手确认） | 记录即可 |

---

## 9. 交付前自检（14 条）

- [ ] `models.py` / `db.py` 零改动（`git diff --stat` 空）
- [ ] `catalog.RULES == 39`；`p_lyric_close` **不在** `RULES`（在 `POSITIVE_RULES`）
- [ ] §4.2.1 的 10 处 `==` 断言全部改成精确新值；`GOLDEN_COUNTS` 是实测写死
- [ ] `test_e1` 的 fold-back delta 已登记，`normalized == old_sys` 未被放宽
- [ ] `story.PATCH_SECTIONS` 生效（`routers/story_plan.py:656` 不再用 `Plan.model_fields`）
- [ ] `run()` 的 `time` 合并是**防御式**（只取 4 个 `_TIME_KEYS`）；`test_story_plan_pipeline.py` **一行未改**
- [ ] `_REVIEWERS["time_review"]` 的 checkpoint 标签字典已补 key；`Finding.area` 含 `"time"`
- [ ] `exec_event` 与 `steps` 并存；`thinking` 心跳走线程+队列且能传异常
- [ ] 后端不含「模型正在选择只读工具」「进行中」；前端不含 `=== "进行中"`；`TheatreView.vue` 不含 4 段静态流程条字面量
- [ ] `Opening.difficulty` 已进 `opening_exclude`；`default` 下 `difficulty==12`、`randbelow(20)` 恰好一次
- [ ] 新动效只用 `transform`/`opacity` + 引 token + 落 `prefers-reduced-motion`
- [ ] 每个生成 SVG 有 `role="img"`+`aria-label` 或 `aria-hidden`
- [ ] `time_gate` 对老 Plan 返回 `skipped`（不是 fail）；`evaluate_gate(plan=None)` 走原路径
- [ ] 只在 T6.9 跑一次全量门禁（XML 读数 6374 口径）；未 push；`dist` 已删
