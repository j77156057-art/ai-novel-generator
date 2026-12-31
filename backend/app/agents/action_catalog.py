"""助手可执行操作目录（单一真源）。

## 为什么需要这个模块

前端历史上把同一个能力分散成「按钮 + 页签 + 薄封装」三套入口。收敛方向是
**让助手自己发现可执行操作**，而不是继续在提示词里写死一份操作清单——提示词
会漂、会和后端路由脱节，而且新增能力时必须改两处。

本模块把「有哪些操作、谁能执行、要不要确认、现在有没有入口」声明成数据，
再由 `list_actions` 只读工具与 `/api/assistant/qa` 在运行时读取。模型看到的是
**本次问题命中的操作**，不是全量清单；提示词里只写「先查目录」，不写具体条目。

## 分级（与前端收敛方案一一对应）

| policy | 含义 | 前端入口 |
| --- | --- | --- |
| `auto_read` | 助手可直接调只读工具执行 | 可移除/降级 |
| `propose_write` | 助手只能提出，用户在卡片上点确认后才执行 | 保留必要确认 |
| `frontend_only` | 破坏性/批量/配置/密钥：必须在前端显式操作 | 必须保留 + 二次确认 |
| `unwired_read` | 只读且后端就绪，但工具与前端入口都还没有 | 助手如实说「暂未接入」 |

`ActionSpec.__post_init__` 把这张表当成约束来校验：档 3 的操作一旦被标成可
自动执行、或自动执行项没绑已注册的只读工具，模块导入就会失败（fail loud），
避免「声明很安全、实际很危险」的漂移。

## 边界

- 本模块**不**执行任何操作、不碰 db、不发 HTTP；它只描述与筛选。
- 触发词是通用词（能力名/意图词），不写死书名、人名、章节号。
- 端点字符串与 `backend/app/routers/*.py` 的装饰器保持一致；这里只是索引，
  真正的请求仍由既有端点处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.agents.registry import ALLOWED_READ_ONLY_TOOLS

ActionCategory = Literal["read", "write", "destructive"]
ActionPolicy = Literal["auto_read", "propose_write", "frontend_only", "unwired_read"]

_CATEGORIES: frozenset[str] = frozenset({"read", "write", "destructive"})
_POLICIES: frozenset[str] = frozenset(
    {"auto_read", "propose_write", "frontend_only", "unwired_read"}
)

#: 策略 → 面向模型的一句话解释（拼进 prompt 时用，避免模型把「可提出」当「已执行」）。
_POLICY_HINTS: dict[str, str] = {
    "auto_read": "可直接执行",
    "propose_write": "只能提出，用户点确认卡片后才执行",
    "frontend_only": "只能由用户在前端页面操作，不得代执行",
    "unwired_read": "功能已就绪但尚未接入，回答时如实说明",
}

#: 同一问句命中多个操作时的排序：能直接做的排前面。
_POLICY_RANK: dict[str, int] = {
    "auto_read": 0,
    "propose_write": 1,
    "frontend_only": 2,
    "unwired_read": 3,
}


@dataclass(frozen=True)
class ActionSpec:
    """一条可被助手发现的操作声明。

    Attributes:
        key: 稳定标识（snake_case），用于日志与前端按 key 分派。
        title: 面向用户的一句话名称。
        summary: 能力边界说明（能做什么、不能做什么）。
        category: read / write / destructive。
        policy: 见模块 docstring 的四档。
        endpoint: 既有后端端点；auto_read 必须为空（走工具，不走 HTTP）。
        method: HTTP 方法，与 endpoint 同现。
        read_tool: `auto_read` 绑定的只读工具名，必须在白名单内。
        frontend_entry: 当前前端入口描述；`frontend_only` 时必须非空，
            这样助手能明确告诉用户「去哪个页面」。
        triggers: 命中词（通用能力词，不含书名/人名/章节号）。
        requires_confirmation: 用户是否必须显式确认。
        batch: 是否批量操作。
        touches_config: 是否改配置/密钥/成本参数。
    """

    key: str
    title: str
    summary: str
    category: ActionCategory
    policy: ActionPolicy
    endpoint: str | None = None
    method: str | None = None
    read_tool: str | None = None
    frontend_entry: str = ""
    triggers: tuple[str, ...] = field(default_factory=tuple)
    requires_confirmation: bool = False
    batch: bool = False
    touches_config: bool = False
    #: 提卡时模型需要填的参数（JSON Schema 的 properties 片段）。
    #: `propose_operation` 会把它随目录一起下发给模型，模型据此填对
    #: segment_no / version_id / genre 等；空 dict = 无参数（服务端自足）。
    params_schema: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.key or not self.title:
            raise ValueError("ActionSpec.key / title 不能为空")
        if self.category not in _CATEGORIES:
            raise ValueError(f"未知 category {self.category!r}")
        if self.policy not in _POLICIES:
            raise ValueError(f"未知 policy {self.policy!r}")

        if self.policy == "auto_read":
            # 自动执行只允许只读，且必须绑一个真实注册过的只读工具。
            if self.category != "read":
                raise ValueError(f"{self.key}: auto_read 只能是 read")
            if self.read_tool not in ALLOWED_READ_ONLY_TOOLS:
                raise ValueError(
                    f"{self.key}: auto_read 必须绑定白名单内的只读工具，"
                    f"收到 {self.read_tool!r}"
                )
            if self.endpoint or self.method:
                raise ValueError(f"{self.key}: auto_read 走工具，不应再声明端点")
            if self.requires_confirmation or self.batch or self.touches_config:
                raise ValueError(
                    f"{self.key}: auto_read 不得要求确认/批量/改配置"
                )
        elif self.policy in ("propose_write", "frontend_only", "unwired_read"):
            if not self.endpoint or not self.method:
                raise ValueError(f"{self.key}: {self.policy} 必须声明 endpoint + method")
            if self.read_tool:
                raise ValueError(f"{self.key}: {self.policy} 不应绑定读工具")
        if self.policy == "unwired_read" and self.category != "read":
            raise ValueError(f"{self.key}: unwired_read 只能是 read")

        if self.category == "destructive":
            # 批次二（2026-12-08）：破坏性操作不再强制 frontend_only ——
            # agent 可以提出，但必须落成一张带确认词的卡片（两步确认），
            # 写路径仍然只在用户点确认后由前端调用。
            if self.policy not in ("frontend_only", "propose_write"):
                raise ValueError(
                    f"{self.key}: 破坏性操作只能 propose_write（提卡 + 用户确认）"
                    f" 或 frontend_only（仅前端），收到 {self.policy!r}"
                )
            if not self.requires_confirmation:
                raise ValueError(f"{self.key}: 破坏性操作必须 requires_confirmation=True")
        if self.policy == "frontend_only" and not self.frontend_entry:
            raise ValueError(f"{self.key}: frontend_only 必须写明前端入口")
        if self.policy == "frontend_only" and not self.requires_confirmation:
            raise ValueError(f"{self.key}: frontend_only 必须 requires_confirmation=True")

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "summary": self.summary,
            "category": self.category,
            "policy": self.policy,
            "policy_hint": _POLICY_HINTS[self.policy],
            "endpoint": self.endpoint,
            "method": self.method,
            "read_tool": self.read_tool,
            "frontend_entry": self.frontend_entry,
            "triggers": list(self.triggers),
            "requires_confirmation": self.requires_confirmation,
            "batch": self.batch,
            "touches_config": self.touches_config,
            "params_schema": dict(self.params_schema),
        }


# ====================================================================
# 目录
# ====================================================================
#
# 端点写法与 routers 装饰器一致；`{project_id}` 是路径参数占位，不是本机路径。

ACTIONS: tuple[ActionSpec, ...] = (
    # ---------- auto_read：助手已能直接做的只读操作 ----------
    ActionSpec(
        key="character_profile",
        title="查角色人设与关系",
        summary="按角色名返回人设与关系出边；只读，不写图谱。",
        category="read",
        policy="auto_read",
        read_tool="get_character_profile",
        triggers=("角色", "人物", "人设", "人物关系", "关系网"),
    ),
    ActionSpec(
        key="plot_reminders",
        title="查未填坑与角色约束",
        summary="返回未填坑清单与角色约束；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_reminders",
        triggers=("未填坑", "挖坑", "伏笔", "坑", "提醒"),
    ),
    ActionSpec(
        key="generation_review",
        title="读已生成段落",
        summary="读取本项目已生成的段（可按段号定向）；只读。",
        category="read",
        policy="auto_read",
        read_tool="read_generation_segments",
        triggers=("段落", "这段", "这一段", "上一段", "最新一段", "正文"),
    ),
    ActionSpec(
        key="corpus_search",
        title="检索参考语料",
        summary="对参考语料做混合检索；只读，不代表本项目正文。",
        category="read",
        policy="auto_read",
        read_tool="search_novel_chunks",
        triggers=("语料", "参考", "原文片段", "检索"),
    ),
    ActionSpec(
        key="corpus_audit",
        title="语料审核",
        summary="按空/超短/重复/注入串/缺画像/缺向量等规则只读体检语料。",
        category="read",
        policy="auto_read",
        read_tool="audit_corpus",
        triggers=("语料审核", "语料质量", "语料重复", "分片质量"),
    ),
    ActionSpec(
        key="kg_audit",
        title="图谱审核",
        summary="检查孤儿节点、角色名冲突、已死角色挂坑、稳定共现无边；只读。",
        category="read",
        policy="auto_read",
        read_tool="audit_kg",
        triggers=("图谱审核", "图谱质量", "关系遗漏", "孤儿节点"),
    ),
    ActionSpec(
        key="generation_audit",
        title="生成物审核",
        summary="按规则只读检查生成正文的一致性与重复等问题。",
        category="read",
        policy="auto_read",
        read_tool="audit_generation",
        triggers=("生成审核", "生成质量", "正文检查"),
    ),
    ActionSpec(
        key="log_analysis",
        title="日志分析",
        summary="按规则只读分析运行日志里的失败与异常模式。",
        category="read",
        policy="auto_read",
        read_tool="analyze_logs",
        triggers=("日志", "报错", "失败原因", "异常"),
    ),
    ActionSpec(
        key="bible_summary",
        title="读设定与大纲",
        summary="读取项目设定、前提与大纲原文，不做二次创作。",
        category="read",
        policy="auto_read",
        read_tool="summarize_bible",
        triggers=("设定", "大纲", "梗概", " premise"),
    ),
    ActionSpec(
        key="flavor_memory",
        title="查 AI 腔历史治法",
        summary="查询 AI 腔问题历史处理记录；未命中时必须说明无记录。",
        category="read",
        policy="auto_read",
        read_tool="query_ai_flavor_memory",
        triggers=("ai腔", "AI 腔", "机器味", "翻译腔"),
    ),
    ActionSpec(
        key="retrieval_trace",
        title="查检索轨迹",
        summary="查看最近检索的命中与空召回，判断检索是否跑偏；只读。",
        category="read",
        policy="auto_read",
        read_tool="inspect_retrieval_trace",
        triggers=("检索轨迹", "召回", "检索跑偏", "检索结果"),
    ),
    ActionSpec(
        key="catalog_browse",
        title="浏览作品目录",
        summary="浏览分卷/章节结构；只读。",
        category="read",
        policy="auto_read",
        read_tool="browse",
        triggers=("目录", "章节列表", "分卷", "有哪些章"),
    ),

    # ---------- propose_write：助手提出、用户点确认 ----------
    ActionSpec(
        key="invoke_generation",
        title="调动生成/改写单段",
        summary="对某一段发起生成或改写；会覆盖既有段落，必须用户确认。",
        category="write",
        policy="propose_write",
        endpoint="/api/assistant/invoke-generation",
        method="POST",
        triggers=("重写", "改写", "续写", "再写一段", "重生成"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="choose_chapter_replan",
        title="采用章节重规划方向",
        summary=(
            "采用当前章目标未完成后的回修、过渡或保留偏离方案。只绑定最新正文与大纲版本，"
            "先由 Agent 在讨论中说明取舍，再由作者确认。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/generations/{project_id}/{generation_id}/chapter-replan-choice",
        method="PUT",
        params_schema={
            "generation_id": {"type": "integer", "minimum": 1},
            "choice": {"type": "string", "enum": ["auto", "revise", "bridge", "keep", "pause"]},
            "revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        },
        triggers=("选择过渡", "采用回修方案", "保留偏离", "按这个重规划", "我选这个方案"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="create_proposal",
        title="创建编辑提案",
        summary="把用户自己敲定的改法落成提案；助手不代写正文，需用户确认创建。",
        category="write",
        policy="propose_write",
        endpoint="/api/assistant/proposals",
        method="POST",
        triggers=("提案", "改成", "替换成", "建议修改"),
        requires_confirmation=True,
    ),
    # ---- 章纲编辑（2026-12-08 补写）：让 agent 能改章纲，不必跳章纲页 ----
    ActionSpec(
        key="chapter_outline_edit",
        title="编辑单章章纲",
        summary=(
            "改写某一章的章纲正文。提卡前先跑确定性校验（章号/时间窗/权威外物件），"
            "不通过就如实说明哪里不合规、不提必然失败的卡。"
            "写入要求确认 + 项目指纹一致；设定在此期间改过会 409 让你重读。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/chapter-outline/{chapter}",
        method="PUT",
        frontend_entry="章纲页逐章编辑（或交给助手提卡）",
        params_schema={
            "chapter": {"type": "integer", "minimum": 1,
                        "description": "要改第几章"},
            "entry": {"type": "string",
                      "description": "这一章的新章纲全文，格式「第N章《标题》：事件」"},
        },
        triggers=("章纲", "改章纲", "大纲", "第几章写什么", "补章纲", "调整章节"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="chapter_outline_remove",
        title="清空单章章纲",
        summary=(
            "把某一章显式标记为缺失（写空串）。章纲会从该章起留空，"
            "不可撤销（需要重新编辑）；已写正文不受影响。"
        ),
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/chapter-outline/{chapter}",
        method="DELETE",
        frontend_entry="章纲页逐章删除（或交给助手提卡）",
        params_schema={
            "chapter": {"type": "integer", "minimum": 1,
                        "description": "要清空第几章"},
        },
        triggers=("删除章纲", "清空章纲", "去掉这章", "这章不用了"),
        requires_confirmation=True,
    ),
    # ---- 素材包（2026-12-08 收敛项目资产）：增 / 改 / 删 ----
    ActionSpec(
        key="material_add",
        title="新增一条素材",
        summary=(
            "往本书素材包里手动加一条（书名/文章/资料）。用户自己提供的素材"
            "直接标 usable；不联网、不调模型。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/materials",
        method="POST",
        frontend_entry="素材包页「新增素材」（或交给助手提卡）",
        params_schema={
            "title": {"type": "string", "description": "素材标题（必填）"},
            "summary": {"type": "string", "description": "一句话摘要"},
            "use_case": {"type": "string", "description": "适用处（哪类场景/章节）"},
            "category": {"type": "string", "description": "分类（如 民俗 / 医学 / 历史）"},
            "published_year": {"type": "integer", "description": "出版/发生年份"},
            "url": {"type": "string", "description": "来源链接"},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        triggers=("加素材", "新增素材", "添加素材", "加一条素材", "加个素材",
                  "素材包里加", "记一条素材", "往素材包加"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="material_update",
        title="修改一条素材",
        summary="改素材包某一条的标题/摘要/适用处/年份/链接/标签/状态。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/materials/{material_id}",
        method="PATCH",
        frontend_entry="素材包页条目编辑（或交给助手提卡）",
        params_schema={
            "material_id": {"type": "integer", "minimum": 1},
            "title": {"type": "string"},
            "summary": {"type": "string"},
            "use_case": {"type": "string"},
            "category": {"type": "string"},
            "published_year": {"type": "integer"},
            "url": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "status": {"type": "string", "enum": ["raw", "usable", "hidden"]},
        },
        triggers=("改素材", "修改素材", "更新素材", "素材改了", "把这条素材",
                  "素材包里改"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="material_delete",
        title="删除一条素材",
        summary="从素材包删掉一条；不可撤销（需要重新添加）。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/materials/{material_id}",
        method="DELETE",
        frontend_entry="素材包页条目删除（或交给助手提卡）",
        params_schema={
            "material_id": {"type": "integer", "minimum": 1},
        },
        triggers=("删素材", "删除素材", "删掉素材", "去掉这条素材",
                  "素材包里删"),
        requires_confirmation=True,
    ),
    # ---- 设定卡 / 角色卡（项目资产）：增 / 改 / 删 ----
    ActionSpec(
        key="story_card_add",
        title="新增一张设定卡",
        summary="给项目新增一张设定卡（人物 / 势力 / 场景 / 道具 / 规则 / 自定义）。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/story-cards",
        method="POST",
        frontend_entry="项目设置 → 生成控制台 → 设定卡",
        params_schema={
            "kind": {"type": "string",
                     "enum": ["character", "faction", "scene", "item", "rule", "custom"]},
            "title": {"type": "string"},
            "fields": {
                "type": "object",
                "description": "字段名用英文，值为文本。人物卡可填 identity、personality、motivation、"
                               "current_goal、speech、sample_lines、known_facts、forbidden_knowledge、"
                               "belief、relations。场景卡可填 scene_type、location、time。",
            },
        },
        triggers=("加设定卡", "新增设定卡", "添加设定卡", "加个角色卡",
                  "加张道具卡", "加一张卡", "加个场景卡"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="story_card_update",
        title="修改一张设定卡",
        summary="改设定卡的标题 / 字段 / 启用状态；不会动正文。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/story-cards/{card_id}",
        method="PATCH",
        frontend_entry="项目设置 → 生成控制台 → 设定卡",
        params_schema={
            "card_id": {"type": "integer", "minimum": 1},
            "character_name": {"type": "string", "description": "只改人物卡字段时可用唯一的原名代替 card_id。"},
            "title": {"type": "string"},
            "fields": {"type": "object", "description": "人物卡只给要改的文本字段。speech 写说话方式及对谁怎样称呼，"
                       "sample_lines 写台词示例，known_facts 写本人已知，forbidden_knowledge 写还不知道的事，"
                       "每行一项。belief 写个人猜测，current_goal 写眼下打算。只将作者明确认可的事实放入已知。"},
            "enabled": {"type": "boolean"},
        },
        triggers=("改设定卡", "修改设定卡", "更新设定卡", "改角色卡", "把这张卡",
                  "改张卡", "说话方式", "台词示例", "人物声口", "还不知道的事", "称呼习惯"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="story_card_delete",
        title="删除一张设定卡",
        summary="删掉一张设定卡；不可撤销（需要重新建）。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/story-cards/{card_id}",
        method="DELETE",
        frontend_entry="项目资产 → 设定卡条目删除（或交给助手提卡）",
        params_schema={
            "card_id": {"type": "integer", "minimum": 1},
        },
        triggers=("删设定卡", "删除设定卡", "删掉设定卡", "删掉这张卡",
                  "删张卡"),
        requires_confirmation=True,
    ),
    # ---- 力量体系 / 副本结构 / 人物模板（2026-12-08 收敛项目资产的第二段）----
    # 三者都是「整表保存」端点：卡片里给的是**保存后的完整结构**，
    # 服务端会先读现状把没点名的部分补齐，避免只改分层却清空体系。
    ActionSpec(
        key="power_system_save",
        title="保存力量体系与档位分层",
        summary=(
            "改写项目的修炼体系（体系 → 境界 → 小境界）与群像档位分层。"
            "只保存用户确认过的结构，不改正文；不给的字段保留现状。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/power-system",
        method="POST",
        frontend_entry="项目资产 → 力量体系「保存」（或交给助手提卡）",
        params_schema={
            "systems": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "体系数组，每项 {名称, 说明, 类型, 境界:[{名称, 说明, "
                    "档位, 小境界:[{名称, 说明}]}]}；不给 = 保留现有体系"
                ),
            },
            "tiers": {
                "type": "array",
                "items": {"type": "object"},
                "description": "档位分层数组，每项 {名称, 档位, 人数, 特征}；不给 = 保留现有分层",
            },
        },
        triggers=("力量体系", "修炼体系", "境界体系", "境界阶梯", "改境界",
                  "设境界", "加境界", "档位分层", "设计一套体系"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="power_system_clear",
        title="清空力量体系",
        summary="把项目的体系与档位分层一起清空；不可撤销。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/power-system",
        method="POST",
        frontend_entry="项目资产 → 力量体系（或交给助手提卡）",
        params_schema={},
        triggers=("清空力量体系", "清空修炼体系", "删掉修炼体系", "删力量体系",
                  "去掉境界体系", "清空境界"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="dungeons_save",
        title="保存副本结构",
        summary=(
            "写入副本表（无限流 / 规则怪谈的骨架）：每个副本含背景、准入、规则、"
            "通路、结算与代价继承；会覆盖整张副本表。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/dungeons",
        method="POST",
        frontend_entry="项目资产 → 副本结构「保存」（或交给助手提卡）",
        params_schema={
            "dungeons": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "副本数组，每项 {seq?, title(必填), background, entry, "
                    "rules, routes, settle, cost, chapter_from?, chapter_to?}；"
                    "rules 可以是字符串或字符串数组"
                ),
            },
        },
        triggers=("加副本", "新增副本", "改副本", "副本结构", "副本表",
                  "加一个副本", "设计副本", "写副本"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="dungeons_clear",
        title="清空副本结构",
        summary="删掉全部副本；不可撤销。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/dungeons",
        method="POST",
        frontend_entry="项目资产 → 副本结构（或交给助手提卡）",
        params_schema={},
        triggers=("清空副本", "删掉副本", "删除副本", "副本全删", "不要副本了"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="character_template_apply",
        title="应用人物塑造模板",
        summary="把模板库里某一份人物模板应用到本项目；只记引用，不改正文。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/character-templates/apply",
        method="POST",
        frontend_entry="项目资产 → 人物模板「应用」（或交给助手提卡）",
        params_schema={
            "template_id": {
                "type": "string",
                "description": "模板产物 id（形如 full:9a3f1166f4e6:1f2a3b4c，人物模板页能看到）",
            },
        },
        triggers=("应用人物模板", "换人物模板", "套用人物模板", "人物塑造模板",
                  "用这个模板"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="character_template_clear",
        title="取消应用人物模板",
        summary="只清掉项目上的模板引用；模板库产物与正文都不动。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/character-template",
        method="DELETE",
        frontend_entry="项目资产 → 人物模板「取消应用」（或交给助手提卡）",
        params_schema={},
        triggers=("取消人物模板", "清掉人物模板", "移除人物模板", "不用人物模板"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="character_deep_start",
        title="启动人物深度画像",
        summary=(
            "对指定角色做全书出场聚合（map-reduce，每角色约 8 个窗口组 + 一次汇总），"
            "产出证据可回溯的深度人物档案。高成本后台任务（约 15–60 分钟），"
            "不阻塞当前生成；用户可指定角色与人数（最多 6 人）。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/character-profiles/deep",
        method="POST",
        frontend_entry="项目页 → 参考书分析卡「人物深度画像」（或交给助手提卡）",
        params_schema={
            "characters": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要深度分析的角色名（来自该书声纹卡）；不传则取主角/女主前 N",
            },
            "max_characters": {
                "type": "integer",
                "description": "最多分析几个角色（1–6，默认 3）；用户点名控制成本",
            },
            "max_groups": {
                "type": "integer",
                "description": "每角色最多几个 map 组（1–16，默认 8）；越大覆盖越全、成本越高",
            },
        },
        triggers=("深度画像", "角色深度画像", "人物深度画像", "深度人物分析",
                  "深度分析这个角色", "全量人物画像", "深度角色档案"),
        requires_confirmation=True,
    ),
    # ---- 角色卡 / 全书摘要 / 流派方法包（2026-12-09 收敛剩余隐藏页）----
    ActionSpec(
        key="character_card_save",
        title="保存角色卡档案",
        summary=(
            "按角色名保存整张档案卡（身份 / 武器·功法·能力 / 声纹 / 关系）。"
            "会覆盖该角色现有卡的字段，不改正文；角色不存在时会新建空壳档案。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/character-cards",
        method="POST",
        frontend_entry="项目资产 → 角色卡「保存」（或交给助手提卡）",
        params_schema={
            "name": {"type": "string", "description": "角色名（必填）"},
            "card": {
                "type": "object",
                "description": (
                    "整张卡，字段名用中文分组："
                    "身份{性别,年龄,外貌,身份职业,出身背景}；"
                    "能力{武器,功法,能力,能力上限}（前三项是 [{名称,说明}]）；"
                    "声纹{口头禅,句长,用词…}；关系{角色名: 关系描述}"
                ),
            },
        },
        triggers=("角色卡档案", "改角色卡", "更新角色卡", "角色的武器",
                  "角色的功法", "角色声纹", "补全角色卡"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="book_digest_start",
        title="生成全书摘要",
        summary=(
            "对一本参考语料提交全书摘要后台任务（自动 / 整本 / 检索三档）。"
            "只产摘要，不改正文；会消耗模型额度。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/digests",
        method="POST",
        frontend_entry="项目资产 → 全书摘要「生成」（或交给助手提卡）",
        params_schema={
            "novel_id": {"type": "integer", "minimum": 1,
                         "description": "要做摘要的参考语料 id；本项目只有一本时可省略"},
            "mode": {"type": "string", "enum": ["auto", "whole", "retrieval"],
                     "description": "自动 / 整本 / 检索；默认 auto"},
            "target_ratio": {"type": "number",
                             "description": "压缩比（输出 ≤ 输入 / 该值），1~100，默认 10"},
            "force": {"type": "boolean", "description": "已有摘要也强制重算"},
        },
        triggers=("全书摘要", "做摘要", "摘要这本书", "压缩摘要", "提炼摘要",
                  "生成书籍摘要"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="genre_pack_save",
        title="保存流派方法包",
        summary="把一份校验过的方法包存进自定义包库（默认启用）；不认的流派先研究再保存。",
        category="write",
        policy="propose_write",
        endpoint="/api/genre-packs",
        method="POST",
        frontend_entry="流派方法包页「保存草稿」（或交给助手提卡）",
        params_schema={
            "pack": {
                "type": "object",
                "description": "完整方法包（含 id / title / match / families / moments / sections）",
            },
            "status": {"type": "string", "enum": ["draft", "active", "disabled"],
                       "description": "保存后的状态，默认 active"},
        },
        triggers=("保存方法包", "保存流派包", "存这个流派包", "保存流派方法包"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="genre_pack_toggle",
        title="启用或停用流派方法包",
        summary="改自定义方法包的状态；停用后不参与生成提示词。",
        category="write",
        policy="propose_write",
        endpoint="/api/genre-packs/{pack_id}",
        method="PATCH",
        frontend_entry="流派方法包页状态开关（或交给助手提卡）",
        params_schema={
            "pack_id": {"type": "string", "description": "方法包 id"},
            "status": {"type": "string", "enum": ["draft", "active", "disabled"]},
        },
        triggers=("启用方法包", "停用方法包", "关掉流派包", "打开流派包"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="genre_pack_delete",
        title="删除流派方法包",
        summary="删掉一条自定义方法包；内置包不受影响，删除不可撤销。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/genre-packs/{pack_id}",
        method="DELETE",
        frontend_entry="流派方法包页「删除」（或交给助手提卡）",
        params_schema={
            "pack_id": {"type": "string", "description": "方法包 id"},
        },
        triggers=("删除方法包", "删流派包", "删掉方法包", "删除流派方法包"),
        requires_confirmation=True,
    ),

    # ---------- frontend_only：破坏性 / 批量 / 配置 / 密钥 ----------
    ActionSpec(
        key="snapshot_rollback",
        title="快照回滚",
        summary="把项目回滚到某个快照；不可撤销。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/snapshots/rollback",
        method="POST",
        frontend_entry="项目页步骤 6「重写快照与回滚」→ 按段列表的「回滚到这条」",
        params_schema={
            "segment_no": {"type": "integer", "minimum": 1},
            "snapshot_id": {"type": "integer", "minimum": 1},
        },
        triggers=("回滚", "恢复到快照", "撤销到之前"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="snapshot_rollback_group",
        title="分组批量回滚",
        summary="按分组批量回滚多个快照；不可撤销。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/snapshots/rollback-group",
        method="POST",
        frontend_entry="项目页步骤 6「重写快照与回滚」→ 按整组操作列表的「整组回滚」",
        triggers=("批量回滚", "回滚一组"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="version_restore",
        title="版本回滚",
        summary="恢复某个历史版本；会覆盖当前内容。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/versions/{version_id}/restore",
        method="POST",
        frontend_entry="项目页步骤 6「版本历史与恢复」→ 版本行的「恢复到此版本」",
        params_schema={"version_id": {"type": "integer", "minimum": 1}},
        triggers=("版本回滚", "恢复版本", "历史版本"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="proposal_apply",
        title="应用编辑提案",
        summary="把已通过的提案写进正文。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/proposals/{proposal_id}/apply",
        method="POST",
        frontend_entry="项目页步骤 6「待应用提案」→ 已批准提案行内「应用」（单条）",
        params_schema={"proposal_id": {"type": "integer", "minimum": 1}},
        triggers=("应用提案", "落盘提案"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="proposal_apply_selected",
        title="批量应用提案",
        summary="一次应用多条提案；批量改正文。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/proposals/apply-selected",
        method="POST",
        frontend_entry="项目页步骤 6「待应用提案」→ 勾选后「应用选中」",
        params_schema={
            "proposal_ids": {"type": "array", "items": {"type": "integer"}},
        },
        triggers=("批量应用", "全部应用"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="clean_corpus",
        title="语料清洗",
        summary="批量清洗语料库；会改动语料数据。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/assistant/clean-corpus",
        method="POST",
        frontend_entry="语料页「语料清洗」卡片 → 扫描并复核（不写正文，只产 pending 提案）",
        params_schema={
            "novel_id": {"type": "integer", "minimum": 1},
            "limit": {"type": "integer", "minimum": 1},
        },
        triggers=("清洗语料", "语料清洗"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="kg_rebuild",
        title="重建图谱",
        summary="按已生成正文批量重建图谱；耗时且覆盖现图。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/build-kg-from-generations",
        method="POST",
        frontend_entry="项目页⑦「建/重建图谱」按钮",
        triggers=("重建图谱", "重新建图", "图谱重建"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="narrative_rebuild",
        title="重建叙事层",
        summary=(
            "从参考语料重新提炼叙事档案（L2/L3 叙事规则 + 证据账本）。"
            "与「启动文风提炼」是同一件事：都走后台任务，可看进度、可续跑。"
        ),
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/build-narrative",
        method="POST",
        frontend_entry="项目页步骤①「保存并开始提炼」（后台任务，可看进度）",
        triggers=("重建叙事", "叙事层重建", "重建叙事层"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="kg_worker_requeue",
        title="批抽任务重排",
        summary="把失败的批抽章节重新入队；批量。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/kg-v3/worker/requeue",
        method="POST",
        frontend_entry="KG 工作台「抽取状态」页 → 勾选失败/卡住的行后「重新排队选中」",
        params_schema={
            "run_ids": {"type": "array", "items": {"type": "integer"}},
        },
        triggers=("批抽重排", "重新入队", "重排队列"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="kg_worker_recover",
        title="批抽任务恢复",
        summary="恢复中断的批抽任务；批量。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/kg-v3/worker/recover",
        method="POST",
        frontend_entry="KG 工作台「抽取状态」页 →「恢复卡住的任务」",
        triggers=("批抽恢复", "恢复任务"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="kg_worker_backfill",
        title="批抽回填",
        summary="对历史章节批量回填抽取结果。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/kg-v3/worker/backfill",
        method="POST",
        frontend_entry="KG 工作台「抽取状态」页 →「补抽缺失段」",
        triggers=("批抽回填", "历史回填"),
        requires_confirmation=True,
        batch=True,
    ),
    ActionSpec(
        key="kg_exemption_delete",
        title="删除图谱豁免",
        summary="删除一条豁免规则；会影响后续判定。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/kg-v3/exemptions",
        method="DELETE",
        frontend_entry="KG 工作台「一致性告警」页 → 已豁免列表的「撤销」",
        params_schema={
            "rule": {"type": "string"},
            "entity": {"type": "string"},
        },
        triggers=("删除豁免", "去掉豁免"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="bible_character_remove",
        title="删除角色",
        summary="从设定表删除角色；不可撤销（需走版本恢复）。",
        category="destructive",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/bible/characters/remove",
        method="POST",
        frontend_entry="设定面板角色行的删除按钮",
        params_schema={"name": {"type": "string"}},
        triggers=("删除角色", "移除角色"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="llm_config_save",
        title="保存模型配置",
        summary="写入模型供应商地址与密钥；涉及凭证。",
        category="write",
        policy="frontend_only",
        endpoint="/api/settings/llm",
        method="PUT",
        frontend_entry="设置页 LLM 表单",
        triggers=("改模型", "切换模型", "配置密钥", "api key"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="distill_start",
        title="启动文风提炼",
        summary=(
            "启动一次新的文风提炼；耗时且消耗额度。已有完整结果时按指纹复用缓存；"
            "被中断的半成品要从断点续跑，用 distill_resume。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/distill",
        method="POST",
        frontend_entry="项目页文风档位面板的启动按钮",
        params_schema={
            "tier": {"type": "string", "enum": ["full", "balanced", "fast"]},
            "force": {"type": "boolean"},
        },
        triggers=("提炼", "蒸馏", "文风提炼", "文风蒸馏", "风格提炼", "风格蒸馏"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="distill_resume",
        title="从断点继续提炼",
        summary=(
            "从上次中断处继续文风提炼：已完成的片直接复用、不重复调模型，"
            "只补未完成的部分；后台任务，可能持续几十分钟。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/distill/resume",
        method="POST",
        frontend_entry="项目页文风档位面板的「继续提炼」按钮",
        params_schema={},
        triggers=("继续提炼", "续跑", "断点续跑", "接着蒸馏", "接着提炼",
                  "恢复提炼", "从中断处继续"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="lens_distill_start",
        title="启动镜头蒸馏",
        summary=(
            "从参考语料提炼「叙事镜头」档案（问题/信号/胜率/模式卡）。"
            "与文风提炼并行、写不同字段、互不覆盖；后台任务，会消耗模型额度。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/distill",
        method="POST",
        frontend_entry="项目页镜头档案面板的「提炼镜头」按钮",
        params_schema={
            "tier": {"type": "string", "enum": ["full", "balanced", "fast"],
                     "description": "提炼档位；不传沿用项目当前档位"},
            "force": {"type": "boolean",
                      "description": "True = 同档位也强制重算，忽略缓存"},
        },
        triggers=("镜头蒸馏", "提炼镜头", "生成镜头", "重建镜头", "镜头档案",
                  "观察镜头"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="rule_induction_start",
        title="从参考书归纳写作规则",
        summary=(
            "对一本参考书跑规则归纳：读者打分 → 正负例 → 归纳 → 留出验证 → 写规则卡。"
            "后台任务，会消耗模型额度；写的是规则卡，不改正文。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/rule-induction",
        method="POST",
        frontend_entry="项目页「规则归纳」卡片的「重新归纳规则」按钮",
        params_schema={
            "novel_id": {
                "type": "integer", "minimum": 1,
                "description": "要归纳的参考书 id；不传用项目第一本参考书",
            },
            "max_pairs": {
                "type": "integer", "minimum": 1, "maximum": 20,
                "description": "正负例对数；不传按书长自动缩放（短书 5、长书 9~20）",
            },
        },
        triggers=("规则归纳", "归纳规则", "提炼规则", "规则卡", "重新归纳",
                  "归纳写法", "规则提炼"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="persona_save",
        title="保存角色个性",
        summary=(
            "把用户敲定的角色个性写进剧情圣经的 persona 字段；"
            "只动 persona，不碰姓名/身份/动机，落库后标为 user 来源。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/style-narrative/personas",
        method="POST",
        frontend_entry="项目页角色个性编辑（或交给助手提卡）",
        params_schema={
            "name": {"type": "string", "description": "角色名（必须在剧情圣经里）"},
            "persona": {
                "type": "object",
                "description": (
                    "个性字段对象（身份 / 说话方式 / 行为倾向 / 性格底线 / "
                    "关系网 / 关键经历 的子集）；至少给一个字段"
                ),
            },
        },
        triggers=("保存个性", "写角色个性", "改角色个性", "设定个性",
                  "角色性格", "人物性格", "保存人设"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="voice_cards_build",
        title="构建人物声纹卡",
        summary=(
            "从参考书确定性抽台词 + 模型标属性，构建人物声纹卡；"
            "同步接口，长书可能要几十秒，写的是声纹卡、不改正文。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/voice-cards",
        method="POST",
        frontend_entry="项目资产 → 人物声纹「构建」按钮（或交给助手提卡）",
        params_schema={
            "novel_id": {
                "type": "integer", "minimum": 1,
                "description": "从哪本参考书抽；不传用项目第一本",
            },
            "force": {"type": "boolean",
                      "description": "True = 已建过也重建"},
        },
        triggers=("建声纹卡", "构建声纹", "生成声纹卡", "人物声纹",
                  "抽声纹", "声纹卡重建"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="style_narrative_repair",
        title="修复文风档案冲突",
        summary=(
            "按体检报出的禁用词冲突修当前档案（删词 / 删规则 / 从清单去掉）；"
            "会写项目当前文风档案，不动蒸馏库。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/style-narrative/repair",
        method="POST",
        frontend_entry="项目页文风档案冲突面板的「修复」按钮（或交给助手提卡）",
        params_schema={
            "word": {"type": "string", "description": "要处理的禁用词"},
            "mode": {
                "type": "string",
                "enum": ["remove_word", "drop_rule", "unban"],
                "description": "删词 / 删掉那条规则 / 从禁用清单去掉",
            },
        },
        triggers=("修复文风档案", "修冲突", "删禁用词", "处理禁用词",
                  "文风档案修复", "档案冲突修复"),
        requires_confirmation=True,
    ),
    ActionSpec(
        key="distill_apply",
        title="应用提炼风格",
        summary="把某份提炼结果应用到项目；改生成配置。",
        category="write",
        policy="propose_write",
        endpoint="/api/projects/{project_id}/style-distills/apply",
        method="POST",
        frontend_entry="项目页文风档案库的「应用」按钮",
        params_schema={"distill_id": {"type": "integer", "minimum": 1}},
        triggers=("应用风格", "应用提炼", "应用蒸馏"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="genre_pack_research",
        title="研究新流派并生成方法包",
        summary=(
            "联网检索一个流派的写法，归纳成方法包草稿；用户确认后保存，"
            "之后该流派自动参与构思 / 排纲 / 写正文。研究可走只读工具，"
            "保存必须由用户在前端确认。"
        ),
        category="write",
        policy="propose_write",
        endpoint="/api/genre-packs/research",
        method="POST",
        frontend_entry="项目资产 → 流派方法包",
        params_schema={"genre": {"type": "string"}},
        triggers=("研究流派", "补方法包", "新流派", "没有方法包", "种田流", "赛博朋克"),
        requires_confirmation=True,
        touches_config=True,
    ),
    ActionSpec(
        key="generate_loop",
        title="多段循环生成",
        summary="批量连续生成多段；成本高，需先确认配置。",
        category="write",
        policy="propose_write",
        endpoint="/api/generate-loop",
        method="POST",
        frontend_entry="助手页向导「开始写」（提交后串行逐段生成）",
        triggers=("连续生成", "批量生成", "多章生成"),
        requires_confirmation=True,
        batch=True,
        touches_config=True,
    ),
    ActionSpec(
        key="novel_seed",
        title="播种演示语料",
        summary="写入演示语料，仅供开发/演示；会造数据。",
        category="destructive",
        policy="frontend_only",
        endpoint="/api/novels/seed",
        method="POST",
        frontend_entry="不开放前端入口（仅开发用）",
        triggers=("播种语料", "演示数据"),
        requires_confirmation=True,
        batch=True,
    ),

    # ---------- 诊断 / 运行记录 / 提案 / 版本 / 提示词 / 快照（2026-11-21 接线）----------
    ActionSpec(
        key="project_diagnosis",
        title="项目诊断",
        summary="规则先行的项目体检（未填坑/别名冲突/哨兵/无正文段/文风偏离）；只读，不调模型。",
        category="read",
        policy="auto_read",
        read_tool="run_diagnosis",
        triggers=("诊断", "体检", "哪里有问题"),
    ),
    ActionSpec(
        key="diagnostic_skills",
        title="诊断技能目录",
        summary="列出可用诊断技能、版本、实验状态与授权要求；列目录不授权执行。",
        category="read",
        policy="auto_read",
        read_tool="list_diagnostic_skills",
        triggers=("诊断技能", "有哪些诊断", "技能目录"),
    ),
    ActionSpec(
        key="diagnostic_task",
        title="深度诊断任务",
        summary="按技能跑独立诊断（前情/时间线/绑定/闭集/正文一致性/提示词体检等）；实验技能需用户原话授权。",
        category="read",
        policy="auto_read",
        read_tool="run_diagnostic_task",
        triggers=("深度诊断", "实验性诊断", "一致性核对", "闭集盘点", "提示词体检", "修复规划"),
    ),
    ActionSpec(
        key="body_repair_card",
        title="定点修订卡",
        summary="按诊断出的矛盾构造局部修订待确认卡；只读，不写正文、不落库。",
        category="read",
        policy="auto_read",
        read_tool="prepare_body_repair",
        triggers=("定点修复", "局部修订", "修这一段", "局部改"),
    ),
    ActionSpec(
        key="assistant_runs",
        title="助手运行记录",
        summary="查看历次助手调用的状态与耗时；只读，不新开 run。",
        category="read",
        policy="auto_read",
        read_tool="list_assistant_runs",
        triggers=("运行记录", "调用记录", "助手历史"),
    ),
    ActionSpec(
        key="proposal_list",
        title="提案列表",
        summary="查看编辑提案及其状态；只读，不审批、不应用。",
        category="read",
        policy="auto_read",
        read_tool="list_proposals",
        triggers=("提案列表", "有哪些提案"),
    ),
    ActionSpec(
        key="version_list",
        title="版本历史",
        summary="查看版本快照列表；只读，恢复旧版本需用户在前端确认。",
        category="read",
        policy="auto_read",
        read_tool="list_versions",
        triggers=("版本历史", "版本差异", "diff"),
    ),
    ActionSpec(
        key="prompt_active",
        title="当前提示词",
        summary="查看当前生效提示词的来源（运行时覆写/代码默认）；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_active_prompts",
        triggers=("提示词", "prompt"),
    ),
    ActionSpec(
        key="snapshot_list",
        title="快照列表",
        summary="查看可回滚的正文快照；只读，回滚本身需用户在前端确认。",
        category="read",
        policy="auto_read",
        read_tool="list_snapshots",
        triggers=("快照", "备份点"),
    ),
    ActionSpec(
        key="kg_worldview",
        title="图谱世界观",
        summary="查看世界观维度：势力/地点/体系境界/资源规则，各带证据章号；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_kg_worldview",
        triggers=("世界观", "设定体系"),
    ),
    ActionSpec(
        key="kg_timeline",
        title="图谱时间线",
        summary="查看按章推进的事件时间线（谁/在哪/做了什么/结果）；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_kg_timeline",
        triggers=("时间线", "时间轴"),
    ),
    ActionSpec(
        key="kg_story_context",
        title="故事上下文",
        summary="按「写到第几章」截取前情、未回收伏笔与关键人物状态；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_story_context",
        triggers=("故事上下文", "上下文"),
    ),
    ActionSpec(
        key="text_gate",
        title="无生成章检查",
        summary="查 KG 提取时「该段没有对应正文」的累计次数（按段去重、带告警阈值）；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_text_gate_no_generation",
        triggers=("没有正文", "缺正文", "未生成章节"),
    ),
    ActionSpec(
        key="style_distill_detail",
        title="提炼详情",
        summary="查看单份提炼档案的档位/章数/规则数与文风全文；只读。",
        category="read",
        policy="auto_read",
        read_tool="get_style_distill_detail",
        triggers=("提炼详情", "提炼结果", "蒸馏详情", "蒸馏结果"),
    ),
    # ---------- 文风维度自发现（2026-12-07：从页面改为 agent 提供）----------
    # 这四个只动候选账本，不改正文/语料/配置；采纳只在下一次蒸馏时生效。
    ActionSpec(
        key="dimension_candidates",
        title="看文风维度候选",
        summary="列出平台从语料里发现的新维度候选（状态/得分/证据）；只读候选账本。",
        category="read",
        policy="auto_read",
        read_tool="list_dimension_candidates",
        triggers=("维度", "候选维度", "文风维度", "新维度", "蒸馏维度", "发现维度"),
    ),
    ActionSpec(
        key="dimension_discover",
        title="从语料发现新维度",
        summary=(
            "让平台从参考语料里自由发现「现有维度没覆盖的写法」并落候选账本；"
            "会调一次模型，可能需要几十秒。"
        ),
        category="read",
        policy="auto_read",
        read_tool="discover_dimension_candidates",
        triggers=("发现维度", "挖掘维度", "还有什么维度", "自己长维度", "维度自发现",
                  "发现新写法", "新写法"),
    ),
    ActionSpec(
        key="dimension_verify",
        title="双对比验证候选维度",
        summary="用「违反 vs 满足」「替代写法」两对对比验证候选是否值得保留；只改候选账本。",
        category="read",
        policy="auto_read",
        read_tool="verify_dimension_candidate",
        triggers=("验证维度", "验证候选", "双对比"),
    ),
    ActionSpec(
        key="dimension_decide",
        title="采纳或拒绝候选维度",
        summary=(
            "把已验证的候选标为已采纳（下一次蒸馏生效），或拒绝留痕；"
            "只改候选账本，不改正文/语料/配置。"
        ),
        category="read",
        policy="auto_read",
        read_tool="decide_dimension_candidate",
        triggers=("采纳维度", "拒绝维度", "启用维度", "去掉维度", "采纳候选"),
    ),
    ActionSpec(
        key="distill_plan_preview",
        title="续跑增量预演",
        summary=(
            "预览「继续提炼」会复用/重跑多少片、aux 是否重建、补维几项、"
            "预计片级与后台调用；只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="preview_distill_plan",
        triggers=(
            "继续提炼", "续跑", "增量", "复用多少", "要重跑吗",
            "蒸馏要花多少", "补维",
        ),
    ),
    ActionSpec(
        key="lens_archive",
        title="看镜头档案",
        summary=(
            "列出 active 镜头的问题/信号/胜率/使用次数与模式卡数量；"
            "只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="get_lens_archive",
        triggers=("镜头", "镜头档案", "观察镜头", "胜率", "模式卡"),
    ),
    ActionSpec(
        key="distill_progress",
        title="查蒸馏进度",
        summary=(
            "查看最近几次文风提炼 / 镜头蒸馏 / 全书摘要任务的状态、当前阶段、"
            "片级进度与健康判断（是否卡住）；只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="get_distill_progress",
        triggers=(
            "提炼进度", "蒸馏进度", "镜头蒸馏进度", "跑到哪", "提炼到哪",
            "还在跑吗", "还在提炼", "提炼完成了吗", "蒸馏完成了吗",
            "任务进度", "任务状态", "卡住了吗", "蒸馏卡住",
        ),
    ),
    ActionSpec(
        key="rule_induction_status",
        title="查规则归纳状态",
        summary=(
            "查看本项目参考书的规则归纳状态、章节数、正负例对数与上次结果"
            "（规则数/通过数/precision）；只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="get_rule_induction_status",
        triggers=(
            "规则归纳进度", "规则归纳状态", "归纳跑到哪", "归纳到哪",
            "规则归纳完成了吗", "归纳完成了吗", "规则归纳失败", "归纳失败",
            "规则归纳卡住",
        ),
    ),
    ActionSpec(
        key="subagent_history",
        title="查子 Agent 执行记录",
        summary=(
            "查看最近几轮问答调用过哪些工具、参数、状态、耗时与输出摘要；"
            "只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="list_subagent_runs",
        triggers=(
            "子agent", "子 Agent", "子代理", "工具调用记录", "调用过哪些工具",
            "刚才调用了什么", "工具历史", "执行记录", "子 agent 输出",
        ),
    ),
    ActionSpec(
        key="persona_list",
        title="查角色个性档案",
        summary=(
            "查看角色个性字段（身份/说话方式等）与来源标记；只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="list_project_personas",
        triggers=(
            "角色个性", "人物个性", "个性档案", "角色的性格", "人设档案",
            "怎么说话", "说话方式", "persona",
        ),
    ),
    ActionSpec(
        key="voice_cards_list",
        title="查人物声纹卡",
        summary="查看从参考书抽出的人物说话习惯卡；只读、零模型调用。",
        category="read",
        policy="auto_read",
        read_tool="list_voice_cards",
        triggers=("声纹卡", "人物声纹", "角色声纹", "说话习惯卡", "口癖卡"),
    ),
    ActionSpec(
        key="style_conflicts",
        title="查文风档案冲突",
        summary=(
            "检查文风档案正文是否在用禁用词、会不会挡住生成；只读、零模型调用。"
        ),
        category="read",
        policy="auto_read",
        read_tool="get_style_conflicts",
        triggers=(
            "文风冲突", "禁用词冲突", "档案冲突", "会不会挡生成",
            "文风档案干净吗", "禁用词自相矛盾",
        ),
    ),
    ActionSpec(
        key="corpus_investigation",
        title="蒸馏前调查语料",
        summary=(
            "统计语料特征并归纳「值得提炼哪些维度、哪些维度没素材、有没有该新增的维度」；"
            "只读，不写数据，会调一次模型。"
        ),
        category="read",
        policy="auto_read",
        read_tool="investigate_corpus",
        triggers=("调查语料", "语料调查", "适合蒸什么", "蒸什么维度", "蒸馏前调查"),
    ),
    ActionSpec(
        key="capability_inventory",
        title="盘点已有能力",
        summary=(
            "汇总本项目已具备的能力与完善度（语料/档案/正文/图谱/维度候选/最近蒸馏）；"
            "只读、确定性、不调模型。"
        ),
        category="read",
        policy="auto_read",
        read_tool="capability_inventory",
        triggers=("有什么功能", "已有什么", "做到哪一步", "能力盘点", "完善度", "盘点"),
    ),
    # ---------- 附件（批 10 附件入口接线）----------
    ActionSpec(
        key="read_attachment",
        title="读文本附件",
        summary="分段读取项目里暂存的文本附件；只读，内容不可信。",
        category="read",
        policy="auto_read",
        read_tool="read_attachment",
        triggers=("附件", "这份文件", "这个文件", "txt", "文档"),
    ),
    ActionSpec(
        key="preview_attachment_cleaning",
        title="预览附件清洗",
        summary="预览附件投放前的清洗差异与混书体检；只读，不写库。",
        category="read",
        policy="auto_read",
        read_tool="preview_attachment_cleaning",
        triggers=("会洗掉", "清洗预览", "清洗差异", "预处理"),
    ),
    ActionSpec(
        key="check_attachment_cleaning",
        title="复核附件清洗",
        summary="确定性全量残留 + 抽样模型复核；只读，blocked 时不可投放。",
        category="read",
        policy="auto_read",
        read_tool="check_attachment_cleaning",
        triggers=("检查清洗", "复核", "能不能投放", "质量检查"),
    ),
    # ---------- 本书素材包（只读）----------
    ActionSpec(
        key="material_pack_toc",
        title="看本书素材包目录",
        summary="列出素材包的分类、年份、用途与最近入库标题；只读，不触发调研。",
        category="read",
        policy="auto_read",
        read_tool="material_pack_toc",
        triggers=("素材包", "资料库", "素材目录", "有没有资料", "资料收集"),
    ),
    ActionSpec(
        key="material_pack_search",
        title="检索本书素材包",
        summary="按关键词查可用素材，返回年份、分类与适用处；只读。",
        category="read",
        policy="auto_read",
        read_tool="material_pack_search",
        triggers=("查素材", "找资料", "素材里有没有", "参考资料", "背景资料"),
    ),
    ActionSpec(
        key="material_pack_get",
        title="读取素材内容",
        summary="按素材 id 取具体摘要与用途；只读。",
        category="read",
        policy="auto_read",
        read_tool="material_pack_get",
        triggers=("素材详情", "这条素材", "素材内容", "打开素材"),
    ),
    ActionSpec(
        key="material_pack_by_use",
        title="按用途找素材",
        summary="按「可用在什么地方」检索素材；只读。",
        category="read",
        policy="auto_read",
        read_tool="material_pack_by_use",
        triggers=("用什么素材", "适合什么场景", "章节素材", "用途"),
    ),
    # ---------- 作者性合约（Round 9 P0）：读快照 / 只提议候选 ----------
    ActionSpec(
        key="authorial_contract_read",
        title="读作者性合约",
        summary=(
            "读取作者确认的偏爱锚点、POV 注意点、留白/省略项、逐章策略与待确认提议；只读。"
            "已确认/置顶条目与章节策略会作为软焦点层进入 Writer 初稿/重生成/预检提示词"
            "（Phase B；硬事实与安全优先），不会自动改写已有正文。"
        ),
        category="read",
        policy="auto_read",
        read_tool="get_authorial_contract",
        triggers=("作者性合约", "作者偏爱", "这碟醋", "偏爱锚点", "作者性", "留白点"),
    ),
    ActionSpec(
        key="authorial_contract_propose",
        title="提议作者性条目",
        summary=(
            "从大纲/正文提炼候选偏爱/留白/POV 注意点并写成待确认条目（source=agent,status=proposed）；"
            "pov_misread 可附视角人物/误读对象/可见行动三元组；只写提议、不生效，"
            "不能确认/置顶/停用/改章节策略；作者需在对话提议卡或项目设置里确认。"
        ),
        category="read",
        policy="auto_read",
        read_tool="propose_authorial_contract",
        triggers=("提议作者性", "提炼作者偏爱", "记下偏爱", "作者性条目", "建议留白"),
    ),
)


# ====================================================================
# 查询 / 匹配
# ====================================================================


#: 提卡控制工具：不对应任何 ActionSpec 的 read_tool，但必须让模型看见。
#: 两者都是只读工具（list_actions 只查目录，propose_operation 只构造确认卡），
#: 仍在 ALLOWED_READ_ONLY_TOOLS 白名单内。
_CONTROL_TOOLS: tuple[str, ...] = ("list_actions", "propose_operation")


def model_tool_names() -> tuple[str, ...]:
    """**唯一**的「哪些工具可以给模型看」真源。

    规则：
      - 只取 `auto_read` 绑定的 `read_tool`；
      - 以及 `unwired_read` 里**确实已注册成只读工具**的那些（目前没有：
        它们的 `read_tool` 一律为 None，只有 endpoint）；
      - 必须同时出现在注册表白名单 `ALLOWED_READ_ONLY_TOOLS` 里。

    档 2（`propose_write`）与档 3（`frontend_only`）的**操作 key 永不**进入
    本集合：它们没有 `read_tool`，也不是注册表里的工具。这样「模型能调用
    什么」与「用户必须确认什么」在数据层面就是两个不相交的集合。

    例外（2026-12-09 修）：`list_actions` / `propose_operation` 这两个
    **控制工具**本身只读（一个查目录、一个只构造确认卡，都不写库），但
    它们不对应任何 ActionSpec 的 `read_tool` —— 如果只按上面规则收集，
    模型根本看不到提卡入口，「帮我改第 3 章章纲」永远只会得到一段讨论。
    因此显式并入；它们仍受 `ALLOWED_READ_ONLY_TOOLS` 与 `read_only=True`
    双重约束，真正的写操作依旧只能由用户点确认卡执行。
    """
    from app.agents.registry import ALLOWED_READ_ONLY_TOOLS

    names: list[str] = []
    for spec in ACTIONS:
        if spec.policy not in ("auto_read", "unwired_read"):
            continue
        if not spec.read_tool or spec.read_tool not in ALLOWED_READ_ONLY_TOOLS:
            continue
        if spec.read_tool not in names:
            names.append(spec.read_tool)
    for tool in _CONTROL_TOOLS:
        if tool in ALLOWED_READ_ONLY_TOOLS and tool not in names:
            names.append(tool)
    return tuple(names)


def _iter_actions(
    *, category: str | None = None, policy: str | None = None
) -> list[ActionSpec]:
    if category is not None and category not in _CATEGORIES:
        raise ValueError(f"未知 category {category!r}")
    if policy is not None and policy not in _POLICIES:
        raise ValueError(f"未知 policy {policy!r}")
    return [
        spec
        for spec in ACTIONS
        if (category is None or spec.category == category)
        and (policy is None or spec.policy == policy)
    ]


def list_actions(
    *,
    query: str | None = None,
    category: str | None = None,
    policy: str | None = None,
) -> list[dict[str, Any]]:
    """列出操作目录（可按 query / category / policy 过滤）。

    `query` 非空时复用 `match_actions` 的命中逻辑；为空则返回目录全集。
    """
    def _frozen() -> bool:
        try:
            from app.config import settings
            return bool(getattr(settings, "legacy_engine_frozen", False))
        except Exception:  # noqa: BLE001
            return False

    legacy_keys = {"narrative_rebuild", "style_narrative_repair",
                   "character_template_apply", "character_template_clear"}
    if query and query.strip():
        specs = match_actions(query, limit=len(ACTIONS))
        if category:
            specs = [s for s in specs if s.category == category]
        if policy:
            specs = [s for s in specs if s.policy == policy]
    else:
        specs = _iter_actions(category=category, policy=policy)
    if _frozen():
        specs = [s for s in specs if s.key not in legacy_keys]
    return [spec.to_dict() for spec in specs]


def match_actions(query: str, *, limit: int = 4) -> list[ActionSpec]:
    """按用户问句里的能力词匹配操作。

    确定性匹配、不调模型：宁可漏也不误提——目录只用于让模型知道「能不能做、
    在哪做」，误命中不会执行任何写操作。命中的触发词越长，得分越高。
    """
    text = (query or "").strip().lower()
    if not text:
        return []

    scored: list[tuple[int, int, ActionSpec]] = []
    try:
        from app.config import settings
        frozen = bool(getattr(settings, "legacy_engine_frozen", False))
    except Exception:  # noqa: BLE001
        frozen = False
    legacy_keys = {"narrative_rebuild", "style_narrative_repair",
                   "character_template_apply", "character_template_clear"}
    for spec in ACTIONS:
        if frozen and spec.key in legacy_keys:
            continue
        hits = [t for t in spec.triggers if t and t.lower() in text]
        if not hits:
            continue
        score = sum(len(t) for t in hits)
        scored.append((score, -_POLICY_RANK[spec.policy], spec))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [spec for _, _, spec in scored[: max(1, limit)]]


def actions_prompt_block(query: str, *, limit: int = 4) -> str:
    """把命中的操作渲染成一段上下文；未命中返回空串。

    只列**本次问题命中**的操作，并明确四档策略——避免模型把
    `propose_write` 当成已执行、把 `frontend_only` 当成可以代劳。

    ## 为什么必须写明「这不是全部工具」

    本段只是**按问句关键词筛出的相关操作提示**，不是可用工具全集。
    真机踩过：用户说「再跑一次维度发现」，触发词是「发现维度」而问句是
    「维度发现」，词序不同没命中 → 本段为空 → 模型按旧措辞「目录外一律
    不支持」拒绝了，而它其实**有** `discover_dimension_candidates` 工具。
    所以这里必须说清：能不能做以 tools 数组为准，本段只补充「在哪做、要不要确认」。
    """
    matched = match_actions(query, limit=limit)
    if not matched:
        return ""

    lines = [
        "相关操作提示（按本次问题关键词筛出，**不是**可用工具全集）：",
        "能不能做以你实际拿到的 tools 为准；本段只补充「在哪做、要不要用户确认」。",
    ]
    for spec in matched:
        hint = _POLICY_HINTS[spec.policy]
        entry = (
            f"；入口：{spec.frontend_entry}"
            if spec.policy == "frontend_only" and spec.frontend_entry
            else ""
        )
        lines.append(f"- {spec.title}｜{spec.category}｜{hint}{entry}：{spec.summary}")
    return "\n".join(lines)
