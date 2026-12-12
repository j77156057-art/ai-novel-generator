from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class StrictRequest(BaseModel):
    """**请求体**基类：未知字段一律 422，绝不静默丢弃。

    动机（实测踩过）：`novel_id` 改名为 `novel_ids` 后，若调用方仍提交 `novel_id`，
    pydantic 默认的 `extra="ignore"` 会**静默丢掉**它——接口照样返回 200、一切看起来正常，
    但参考语料根本没生效。README 里的 curl 示例就中过这个坑（已修）。这类"静默无效"
    是排查成本最高的一种故障：没有报错、没有日志、只有结果不对。

    因此所有**请求体**都继承本类，拼错字段直接 fail loud。
    响应模型不继承：出参由我们自己构造，不存在拼写漂移，没必要为此牺牲向后兼容。
    """

    model_config = ConfigDict(extra="forbid")


class NovelOut(BaseModel):
    id: int
    title: Optional[str]
    author: Optional[str]
    platform: Optional[str]
    genre: Optional[str]
    status: Optional[str]
    # 导入时的语料清洗报告（第 8 步）。用户要能看到「洗掉了什么」：
    # 检出串列表 / 各串次数 / 剔除总字数 / 清洗前后字数 / 原文样本。
    clean_report: Optional[dict] = None
    # 这本语料**最大的章节号**（0 = 还没有切分出任何章节）。
    # 「原文边界」输入框靠它定上界，见 routers/novels.py::list_novels。
    max_chapter_no: int = 0

    model_config = {"from_attributes": True}


class ChunkOut(BaseModel):
    id: int
    novel_id: int
    chapter_no: Optional[int]
    idx: int
    text: str

    model_config = {"from_attributes": True}


class UploadResult(BaseModel):
    novel_id: int
    title: Optional[str]
    # imported / imported_review（后者 = 检出混书但未剔除，待人工确认）
    status: Optional[str] = None
    chapters: int
    chunks: int
    # 导入时的清洗报告（第 8 步）：上传响应里随即回显，用户立刻能看到洗掉了什么。
    clean_report: Optional[dict] = None
    # 实际检出的文件编码（utf-8-sig / utf-8 / gb18030）；seed 等内部路径可为空。
    detected_encoding: Optional[str] = None
    # 复用已有语料（content_hash 相同）：调用方据此跳过重复清洗与重复建卡。
    deduplicated: bool = False
    needs_clean: bool = False
    # 自动蒸馏流水线状态（cleaned/queued/running/done/failed）。
    pipeline: Optional[dict] = None
    # 助理附件投放的体检结论：sample_reviewed / review_required / blocked（后者不入库）。
    check_status: Optional[str] = None


class SearchHit(BaseModel):
    chunk_id: int
    chapter_no: Optional[int]
    idx: int
    score: float
    bm25: float
    vector: float
    text: str

    model_config = {"from_attributes": True}


class ProjectCreate(StrictRequest):
    title: str
    target_length: int = 5000
    mode: str = "quick"  # quick | expert
    style_dims: Optional[dict] = None
    outline: Optional[Any] = None
    # 向导字段（可在创建时一并给，也可后续 PATCH）
    genre: Optional[str] = None
    style: Optional[str] = None
    premise: Optional[str] = None
    reference_novel_ids: Optional[list[int]] = None
    generation_length: int = 3000
    # serial=连载长篇（默认）/ short=短篇。校验在 router 层（400 + 中文文案）。
    work_type: str = "serial"
    # 故事权威层：generated_branch（默认，写自己的故事）/
    # reference_anchor（续写锚定，参考书就是用户要接的那本）。
    # 决定可见性策略：锚定路径下参考书有「故事的未来」要防，原创路径没有。
    # 校验在 router 层（400 + 中文文案）。
    story_authority: Optional[str] = "generated_branch"
    # 原文边界（每本书「故事进行到第几章」）。校验在 router 层。
    reference_cutoffs: Optional[list[dict]] = None


class ProjectPatch(StrictRequest):
    """向导分步更新项目字段——每次只传要改的字段。"""

    title: Optional[str] = None
    target_length: Optional[int] = None
    mode: Optional[str] = None
    genre: Optional[str] = None
    style: Optional[str] = None
    premise: Optional[str] = None
    reference_novel_ids: Optional[list[int]] = None
    generation_length: Optional[int] = None
    work_type: Optional[str] = None
    plot_bible: Optional[dict] = None
    status: Optional[str] = None
    # 叙事蒸馏档位（full/balanced/fast）。校验在 router 层做（要回 400 而不是 422），
    # 见 app.style.narrative.resolve_tier。
    narrative_tier: Optional[str] = None
    # 事实来源书 / 续写书（可空；None = 清空）。取值优先级的唯一实现见
    # app.generation.engine._book_for_project。校验（书存在 + 在可写范围内）在 router 层。
    active_novel_id: Optional[int] = None
    continuation_novel_id: Optional[int] = None
    # 原文边界（角色对话/续写共用）。校验（书在已选范围内 + 章节存在）在 router 层。
    reference_cutoffs: Optional[list[dict]] = None
    # 故事权威层（generated_branch / reference_anchor）。校验在 router 层。
    story_authority: Optional[str] = None


class ProjectOut(BaseModel):
    id: int
    title: str
    target_length: int
    mode: str
    status: Optional[str]
    style_dims: Optional[dict] = None
    outline: Optional[Any] = None
    created_at: Optional[datetime]
    # 向导字段
    genre: Optional[str] = None
    style: Optional[str] = None
    premise: Optional[str] = None
    reference_novel_ids: Optional[list[int]] = None
    plot_bible: Optional[dict] = None
    generation_length: int = 3000
    work_type: str = "serial"
    segment_count: int = 0
    # 叙事蒸馏档位（项目级偏好，空=默认完整档）
    narrative_tier: Optional[str] = None
    # 采样章数覆盖：None = 按档位默认口径；0 = 全本；N = 最多 N 章。
    # 必须出现在这里，否则助理改完采样，前端只能从引导上下文里猜。
    narrative_sample_chapters: Optional[int] = None
    # 已落库文风档案（蒸馏库「应用」写入的单槽缓存，生成链路直接读它）。
    # 列表也带它：项目数不多、单条档案体量可控，且前端要据此反映「已应用」状态。
    style_narrative: Optional[dict] = None
    # 并行镜头档案（模式卡 + 跨书镜头）。空 = 未跑过/已失效；
    # 与 style_narrative 互不覆盖，生成时作为独立【镜头档案】块注入。
    narrative_lenses: Optional[dict] = None
    # 事实来源书 / 续写书（NULL = 未指定）。前端两个选择器据此回填。
    active_novel_id: Optional[int] = None
    continuation_novel_id: Optional[int] = None
    # 原文边界（每本书「故事进行到第几章」）：[{"novel_id": 1, "chapter": 40}]。
    # 角色对话 / 续写共用的可见性边界；缺 = 该书整本挡掉（fail closed）。
    reference_cutoffs: Optional[list[dict]] = None
    # 故事权威层：generated_branch（写自己的故事）/ reference_anchor（续写锚定）。
    # 前端据此回填「故事来源」选择器，并决定可见性策略走哪条。
    story_authority: Optional[str] = None
    # 当前项目已应用的人物塑造模板 id（`full:<tier_sig>:<content_hash>`）。
    # 模板库页据此标「已应用」；空 = 没应用过。
    character_template_id: Optional[str] = None

    model_config = {"from_attributes": True}


class ProjectSummaryOut(BaseModel):
    """``GET /api/projects`` 的轻量列表项（书卡 / 导航用）。

    刻意**不含** ``plot_bible`` / ``outline`` / ``style_dims`` /
    ``style_narrative``：这些是单项目详情才需要的重字段。2026-12-09 实测
    50 个项目带全字段返回 **89MB**，书架首屏要几十秒；列表只给书卡与导航
    真正用到的字段，完整资料走 ``GET /api/projects/{id}``。
    """

    id: int
    title: str
    target_length: int = 0
    mode: str = "quick"
    status: Optional[str] = None
    created_at: Optional[datetime] = None
    genre: Optional[str] = None
    style: Optional[str] = None
    premise: Optional[str] = None
    reference_novel_ids: Optional[list[int]] = None
    generation_length: int = 3000
    work_type: str = "serial"
    segment_count: int = 0
    continuation_novel_id: Optional[int] = None
    narrative_tier: Optional[str] = None

    model_config = {"from_attributes": True}


class PlotBibleOut(BaseModel):
    characters: list[dict] = []
    relationships: list[dict] = []
    direction: Optional[str] = None  # 后续走向
    conflicts: list[str] = []  # 剧情冲突
    #: 伏笔：老项目是字符串；2026-11-24 起按 tiers 分档为对象
    #: `{name, tier, truth, hints, reveal_chapter}`，两种形状都要允许。
    foreshadowing: list[dict | str] = []  # 伏笔
    synopsis: Optional[str] = None  # 完整剧情梗概（quick/expert 构思结果）
    # 世界背景（作者手写）。**必须显式声明**：PlotBibleOut 走 pydantic，
    # 未声明的字段会被 model_dump() 静默丢弃 —— 模型给了 background 也会
    # 在落库前消失，而且不报错（与 StrictRequest 那条同源的坑）。
    background: Optional[dict] = None
    # 副本单元（无限流 / 规则怪谈这类）。同样**必须显式声明**：不声明的话
    # 模型产出的 dungeons 会在响应序列化时被静默丢掉，前端与落库都拿不到。
    dungeons: list[dict] = []
    note: Optional[str] = None  # 降级提示（如模型限流时返回本地模板并说明）


class PremiseProposalOut(BaseModel):
    proposals: list[str] = []  # 大模型给出的若干「大概内容」方案
    note: Optional[str] = None  # 降级提示（如模型限流时返回本地模板并说明）


class ExpertQuestionOut(BaseModel):
    questions: list[str] = []  # wayfinder 追问清单
    note: Optional[str] = None


class GenerationOut(BaseModel):
    id: int
    project_id: int
    segment_no: int
    chapter_range: Optional[str]
    text: Optional[str]
    summary: Optional[Any]

    model_config = {"from_attributes": True}
