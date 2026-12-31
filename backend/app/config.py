from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: 仓库根目录（backend/app/config.py → backend → 仓库根）。
#: 凡是从配置读到的相对路径（如 SEED_DIR）都按它解析，不依赖进程启动时的工作目录——
#: 否则 `cd backend` 启动与从仓库根启动会解析到两个不同的目录。
REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_yaml_defaults(path: str) -> dict:
    """读 providers.yaml 默认配置块；缺失或解析失败时返回空 dict（向后兼容老部署）。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    return data


# providers.yaml 默认值：单例加载一次，类字段默认值直接吃进去。
# env 仍可通过 WRITER_* / ASSISTANT_* 覆盖（pydantic-settings env 大小写不敏感）。
_PROVIDERS_YAML = _load_yaml_defaults(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "providers.yaml")
)
_WRITER_DEFAULTS = _PROVIDERS_YAML.get("writer") if isinstance(_PROVIDERS_YAML.get("writer"), dict) else {}
_ASSISTANT_DEFAULTS = _PROVIDERS_YAML.get("assistant") if isinstance(_PROVIDERS_YAML.get("assistant"), dict) else {}
_DISTILLER_DEFAULTS = _PROVIDERS_YAML.get("distiller") if isinstance(_PROVIDERS_YAML.get("distiller"), dict) else {}
#: KG 批抽专用预算块（与 writer 完全独立，不在 6 字段角色配置里）。
_KG_EXTRACT_DEFAULTS = _PROVIDERS_YAML.get("kg_extract") if isinstance(_PROVIDERS_YAML.get("kg_extract"), dict) else {}

#: `kg_extract.provider` 允许的显式渠道值（空 = 跟随主渠道 `llm_provider`）。
#: 与 `_build_channel_provider` 支持的分支同源；**未知值不是配置**，在 Settings
#: 构造时就抛错（启动即失败），绝不静默回退主渠道——回退会把
#: `KG_EXTRACT_PROVIDER=zhiphu` 这类笔误藏成「配置已生效」。
KG_EXTRACT_CHANNELS: frozenset[str] = frozenset(
    {"openrouter", "zhipu", "siliconflow", "minimax", "openai", "dashscope",
     "opencode-go", "command-code", "ollama", "local"}
)

# Assistant / Distiller **显式留空**时的渠道回退表（backend/config/providers.yaml 的注释承诺）：
#   <role>.api_key 为空 → 按 <role>.provider 的渠道名去 legacy 字段取对应 *_api_key
#   <role>.base_url 为空 → 同上取对应 *_base_url
#
# 这里的「legacy」指的是 Writer 路径原本就有的老字段（zhipu_api_key / openrouter_base_url
# 等）——它们早在双轨拆分之前就存在，用户的 key 一直配在这些字段上。Assistant 只是
# **读零拷贝地借一把钥匙**，不写回、不改变 Writer 的任何字段，也不接 Writer 的模型链 /
# 单例 / 超时；两者仍然是完全独立的两条轨道。
#
# 未知渠道名（含空串）不在表内 → 返回 ""（保持「降级 LocalFallback」的既有行为），
# 不抛错：渠道名可能来自运行时 PUT /api/settings/llm 的自由输入。
_LEGACY_CHANNEL_FIELDS: dict[str, tuple[str, str]] = {
    "zhipu": ("zhipu_api_key", "zhipu_base_url"),
    "openrouter": ("openrouter_api_key", "openrouter_base_url"),
    "siliconflow": ("siliconflow_api_key", "siliconflow_base_url"),
    "minimax": ("minimax_api_key", "minimax_base_url"),
    "dashscope": ("dashscope_api_key", "dashscope_base_url"),
    # 通用 OpenAI 兼容接口：没有厂商默认值，端点必须来自本表（用户可覆盖）。
    "openai": ("openai_api_key", "openai_base_url"),
    # Command Code：key 只从环境变量 COMMAND_CODE_GOAT_KEY 读（本字段可空）。
    "command-code": ("command_code_api_key", "command_code_base_url"),
    # opencode go：按量计费网关，key 形如 oc_sk-...，端点有厂商默认值。
    "opencode-go": ("opencode_go_api_key", "opencode_go_base_url"),
    # 本地模型（Ollama / LM Studio）：无需 key，端点默认本机 11434。
    # 注意字段名用 local_llm_* 而不是 ollama_*：Ollama 自己的服务端也会读
    # OLLAMA_MODELS / OLLAMA_HOST，同名会把「模型目录」误当成「模型链」。
    "ollama": ("local_llm_api_key", "local_llm_base_url"),
}

#: 走「渠道 legacy 字段回退」的角色（Writer 有自己的 legacy 路径，不走这张表）。
_CHANNEL_FALLBACK_ROLES: tuple[str, ...] = ("assistant", "distiller")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./novel_dev.db"
    # 模式工坊：生成的 ModePack 与其局存档（本地运行数据，不入库；按仓库根解析）。
    mode_pack_dir: str = str(REPO_ROOT / "backend" / "data" / "mode_packs")
    # 引擎工坊（阶段三）：提案记录、临时 worktree 与门禁产物；默认指向当前仓库工作树。
    engine_workshop_dir: str = str(REPO_ROOT / "backend" / "data" / "engine_workshop")
    engine_workshop_repo: str = str(REPO_ROOT)
    # 创作工坊（写作包）：WritingPack 文件存储与按项目启停记录（不入库）。
    writing_pack_dir: str = str(REPO_ROOT / "backend" / "data" / "writing_packs")
    # 相对路径按 REPO_ROOT 解析（见 app/ingestion/seed.py 的 resolve_seed_dir）。
    seed_dir: str = str(REPO_ROOT / "data" / "seed")
    chunk_size: int = 1200
    chunk_overlap: int = 200
    upload_max_bytes: int = 20_000_000

    # ------------------------------------------------------------------
    # 时代越界护栏（era_guard，独立区块）
    #
    # v17（2026-11-15）**默认打开，且维持 report（只判不拦）**：此前默认关，
    # 已落库章节没有任何时代错误率数据。打开后正文不改、`passed` 不受影响、
    # 不进 `violations`；扫描结果并进 `quality_json.era_check`。
    # 约束注入与扫描留痕是**两个独立子开关**（都默认开）：报告里必须能区分
    # 「本章注没注入那 209 字约束」，否则命中率变化分不清是正文变好还是被压住。
    # 项目没有显式 genre / 世界设定时不注入、不扫描（meta 记 baseline_unknown）。
    # 改写仍必须显式把 ERA_GUARD_MODE 设成 "rewrite"：实验已证明句级独立重写
    # 会把语义拼散（铜镜→导航、电脑→砚台）。
    # ------------------------------------------------------------------
    era_guard_enabled: bool = True
    #: 约束注入开关（默认开）：只决定 system 里加不加那 209 字时代约束。
    #: 与 `era_guard_scan_enabled` **互不牵连**——要纯观测命中率就关它、留着扫描。
    era_guard_prompt_enabled: bool = True
    #: 扫描留痕开关（默认开）：只决定生成后扫不扫、写不写 `quality_json.era_check`。
    #: 关掉后 `era_check.status` 记 `scan_disabled`，不再产命中数。
    era_guard_scan_enabled: bool = True
    era_guard_mode: str = "report"  # report | rewrite
    era_guard_max_rounds: int = 999

    # 通道滥用聚合（v18，只判不拦）：例外通道命中但同句缺引出人（留痕键
    # `channel_hit_no_introducer`）本来逐条只记录；某章扎堆或连续多章出现，
    # 说明通道被当成放行通道用，需要看到。阈值走配置，<=0 关闭对应判定。
    era_channel_abuse_threshold: int = 3  # 单章条数阈值
    era_channel_abuse_streak: int = 2  # 连续章数阈值
    era_channel_abuse_lookback: int = 8  # 回看最近多少条已落库留痕

    # ------------------------------------------------------------------
    # 一致性层（coherence，与文风闸门并排、互不干涉）
    #
    # 查四类硬伤：说话人归属 / 时间线 / 指代 / 伏笔提前点破。判定所需数据全部来自
    # 项目本身（plot_bible / outline / 前文正文 / 已有实体），代码里不写任何书名、
    # 人名、年份、章号。
    #
    # **默认只报不拦**：结果写进 `generations.quality_json["coherence"]`，
    # 不改变文风闸门的 `passed`。要让 definite 级问题触发重写，需显式设
    # COHERENCE_GUARD_MODE=rewrite；设为 off 则连计算都跳过。
    # ------------------------------------------------------------------
    coherence_guard_enabled: bool = True
    coherence_guard_mode: str = "report"  # report | rewrite | off

    # 正文叙事运行时：角色剧场/声纹/场景状态的内部写作约束与写后验收。
    # 默认只报告，不额外触发模型重写，避免把局部修复误报成完整自动修复。
    narrative_runtime_mode: str = "report"  # report | rewrite | block

    # ------------------------------------------------------------------
    # 权威越界检查 K1–K5（第三刀）：默认只报告，不改正文。
    #
    # 改写开关单独一层：即使 COHERENCE_GUARD_MODE=rewrite，权威类命中也要
    # AUTHORITY_REWRITE_ENABLED=1 才进重写——先过「抽 ≥30 条命中、单类精度
    # ≥90%」的标注闸，再打开。
    # ------------------------------------------------------------------
    authority_guard_enabled: bool = True
    authority_rewrite_enabled: bool = False

    # ------------------------------------------------------------------
    # canon 词表来源（KG_CANON_SOURCE，纯增量开关，默认行为不变）
    #
    # legacy：仓库里原来那套 canon —— 从主库已有节点筛出来的约 300 条 v2 词表，
    #         实际读取的是原著层 sqlite 的 new_nodes / new_edges。
    #         **它不是抽取链路的版本号**：抽取链路另有 v2（规则式 extractor）
    #         与 v3（LLM 抽取器），两条并行，与本开关无关。
    # cleaned：清洗后的 63 条 + 人物层复核并入 53 条（104 实体）
    #         → app/kg/data/canon_layers.json（实体层 + 称呼层）。
    #         实体层只放人物；称呼层只收带专名部分的写法（许郎/许公子/许二叔/
    #         魏公/临安公主/白莲道长），纯称谓（大哥/老爷/师父/夫人）不入称呼层。
    #         纯封号只有「唯一原文直证 + 全库唯一归属」可破例（长公主 → 怀庆）。
    # mixed：分域判定，不合成一份名单——人物域用 cleaned，势力/地点域用 legacy
    #         的 faction 节点，但必须过结构化后缀门，power_system/item 整体退出。
    # 读取点只有 app/kg/canon_source.py 一处；cleaned 读不出来时降级 legacy
    # 并记 WARN，绝不当空表（空表会让所有实体被判成 mech_only）。
    # 默认仍是 legacy；mixed 是可选口径，未翻默认值。
    # ------------------------------------------------------------------
    kg_canon_source: str = "legacy"  # legacy | cleaned | mixed

    # ------------------------------------------------------------------
    # 物品持有事实注入（生成侧读通道，2026-11-10）
    #
    # 只读 ``generated.db`` 的 kg_item_holding，不搬表、不 ATTACH、不改数据。
    # 关掉后 build_context 不组装 item_holding_block，prompt 与旧版逐字节相同，
    # 便于 A/B 对照「有/无持有约束」的生成差异。
    # ------------------------------------------------------------------
    kg_item_holding_inject: bool = True
    kg_generated_db: str = str(REPO_ROOT / "backend" / "data" / "generated.db")

    # 集合/上位端点的边级门（canon_source.collection_edge_gate）。
    # 默认关闭：2026-11-10 形态判据复核显示，三种结构判据在 A/B 两组上都做不到
    # 「拦住错的、放行对的」（旧门 1 真错/5 误伤、S 判据 2 真错/4 误伤且 A 组 0 拦、
    # 只按 kind 判组织则 10 真错/41 误伤），门本身净收益为负。
    # 关闭时门函数直接返回 None，边一律 status='active'；集合/上位节点照样保留
    # （mixed 边 710→724 的收益与门无关）。保留开关与 status 列，将来能开。
    kg_collection_gate: bool = False

    # ------------------------------------------------------------------
    # v3 批抽的超时重捞周期（秒）。
    #
    # 背景：写章节的进程可能是短命进程，内存队列随进程退出丢失，库里只剩
    # status=running 的行；旧实现只能等后端重启或人工 requeue 才捞得回来
    # （实测有两章卡在 running 18–30 小时）。worker 线程按本周期扫库，
    # 把超过 STUCK_MINUTES 的 running 行重新入队——不依赖重启。
    # <=0 关闭周期扫描（保留人工 /worker/recover 入口）。
    # ------------------------------------------------------------------
    kg_stuck_sweep_seconds: int = 120

    # 启动时收割「上次进程遗留的 running 行」（`kg.batch_worker.reap_stale_runs`）。
    #
    # 周期扫描（上面那个）只处理**超过 STUCK_MINUTES** 的行；进程被重启时
    # 队列（内存 deque）直接丢失，那一批行永远 running，要等 30 分钟才被扫到。
    # 启动收割把 `started_at` 早于本次启动的 running 行直接标 failed
    # （带 `interrupted` 标记，前端才不会算出「跑了 3 天」）。
    #
    # **默认关闭**：它会写库（改 AgentRun 状态），是否在启动时自动动手由部署方决定。
    # 关闭时仍可手动调 `reap_stale_runs(db)`。
    kg_reap_stale_on_startup: bool = False

    # 作者 agent 的「写后定向自查」（app.generation.author_research）。
    # 默认关闭（2026-11-13）：段 11 实测用段 9 的 1/58 自查 token 只换来与段 9
    # 持平的闸门表现（差 3），且段落类缺口在参考语料里方向相反，检索会帮倒忙。
    # 保留代码与开关，需要做对照实验时显式打开；关闭时 quality_json 记
    # `author_research.status = "disabled"`。
    author_research_enabled: bool = False

    # Embedding（M2 混合检索）
    embedding_provider: str = "dashscope"  # dashscope | local
    embedding_dim: int = 1536
    embedding_model: str = "text-embedding-v3"
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"

    # LLM（M4 分段生成环）—— Writer 路径的全部原始字段，保留不动。
    llm_provider: str = "dashscope"  # dashscope | openrouter | local
    llm_model: str = "qwen-plus"
    llm_base_url: str = ""  # 空则复用 dashscope_base_url

    # OpenRouter（可选 provider：免费大上下文模型）
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # 实测 15 款 :free 模型后选定：
    #   apodex/apodex-1.1-mini:free            ~2.5s/段，中文干净（默认，适合分段循环生成）
    #   nvidia/nemotron-3-super-120b-a12b:free ~5s/段，质量好
    #   nvidia/nemotron-3-ultra-550b-a55b:free ~22s/段，1M 上下文，输出最好（长文用）
    openrouter_model: str = "apodex/apodex-1.1-mini:free"
    # 限流自动切换链（逗号分隔）：当前模型 429/403 时按序换下一个。
    # 默认链 = 实测可用（按速度）：mini → super → lightning → ultra。
    # 未列入：poolside/laguna（中英混杂）、inkling*(403)、gemma-4*(429)、lfm-2.5(400)。
    openrouter_models: str = (
        "apodex/apodex-1.1-mini:free,"
        "nvidia/nemotron-3-super-120b-a12b:free,"
        "nvidia/nemotron-3.5-lightning:free,"
        "nvidia/nemotron-3-ultra-550b-a55b:free"
    )

    # 智谱 GLM（open.bigmodel.cn）：GLM-4-Flash 系列免费不限 token，中文写作强，国内低延迟。
    # 默认升级到 glm-4-flash-250414（2025-04 快照）：7 类抽取全填，event_type 多样化，
    # in_story_date 100% 填充，knowledge/state/foreshadows 从 0 提升到 8/6/4，速度 -37%。
    # 依据：实测 N=4（raw 数据未入库，仅本地保留）。
    zhipu_api_key: str = ""
    zhipu_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    zhipu_model: str = "glm-4-flash-250414"
    # 候选链：250414（默认，最优抽取）→ 旧 glm-4-flash（回退）→ glm-z1-flash（带推理）
    # → glm-4.6 / glm-4.5-air（付费档，长文与复杂结构更好）。链尾两款不免费，仅作末位兜底。
    zhipu_models: str = "glm-4-flash-250414,glm-4-flash,glm-z1-flash,glm-4.6,glm-4.5-air"

    # 硅基流动 SiliconFlow（api.siliconflow.cn）：国产开源模型最全，新用户送 2000 万 token
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    siliconflow_model: str = "Qwen/Qwen2.5-7B-Instruct"
    siliconflow_models: str = (
        "Qwen/Qwen2.5-7B-Instruct,"
        "THUDM/glm-4-9b-chat,"
        "Qwen/Qwen3-8B,"
        "Qwen/Qwen2.5-72B-Instruct"
    )

    # MiniMax（国内站 api.minimaxi.com；key 仅国内站有效，国际站 401）
    # 2026-10-12 实测 9 款模型：只有 M3.1-Flash-Preview 把推理放在独立字段 reasoning_content，
    # content 干净（JSON 可直接解析、中文质量好）；M3/M2.7/M2.5 等把 <think> 混进 content，
    # 且传 thinking:{"type":"disabled"} 无效。故默认与切换链均只用 M3.1-Flash-Preview；
    # 2026-11-13：MiniMax-Text-01 已下线（404 "is no longer available"），移出默认链，
    # 否则链尾每次回退都是一次注定失败的 404，把真错误伪装成「网络 404」。
    minimax_api_key: str = ""
    minimax_base_url: str = "https://api.minimaxi.com/v1"
    minimax_model: str = "MiniMax-M3.1-Flash-Preview"
    minimax_models: str = "MiniMax-M3.1-Flash-Preview"
    #: 老键兜底：角色级 `*_thinking` 留空且渠道是 minimax 时，取本值当思考档
    #: （env `MINIMAX_REASONING_EFFORT`）。仍为空则回落 `DEFAULT_THINKING`（high）。
    #: 角色级显式值优先于本键——新键优先、老键继续可用。
    minimax_reasoning_effort: str = ""

    # 阿里百炼 DashScope（兼容 OpenAI 协议）
    dashscope_models: str = "qwen-plus,qwen-max,qwen-turbo,qwen-flash"

    # ------------------------------------------------------------------
    # 通用 OpenAI 兼容接口（新增渠道 "openai"）
    #
    # 不是某一家厂商：任何实现了 /chat/completions + Bearer 鉴权的服务都能接
    # （OpenAI 官方 / 自建 one-api / vLLM / LM Studio / LocalAI / 中转站…）。
    # 因此 base_url **必须由用户给完整地址**（形如 https://xxx/v1），
    # 默认仅回落到官方 https://api.openai.com/v1。
    # 复用既有的 OpenAICompatibleChatProvider（纯 stdlib urllib），零新增依赖。
    # ------------------------------------------------------------------
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_models: str = "gpt-4o-mini,gpt-4o"

    # ------------------------------------------------------------------
    # Command Code（OpenAI 兼容网关，按量计费）
    #
    # key 只从环境变量 COMMAND_CODE_GOAT_KEY 读（命令行 `$env:...` 或进程环境），
    # 不落盘；`command_code_api_key` 仅用于「设置页临时覆盖」，留空即用环境变量。
    # 模型 id 带厂商前缀，与 opencode-go 的 `deepseek-v4.1-flash` 不是同一个串。
    # ------------------------------------------------------------------
    command_code_api_key: str = ""
    command_code_base_url: str = "https://api.commandcode.ai/provider/v1"
    command_code_model: str = "deepseek/deepseek-v4.1-flash"
    command_code_models: str = "deepseek/deepseek-v4.1-flash"

    # ------------------------------------------------------------------
    # opencode go（OpenAI 兼容网关，按量计费）
    #
    # 与 command-code 是两条独立通道（额度独立），模型 id 也不同：
    # 这里不带厂商前缀（`deepseek-v4.1-flash`）。
    # 必需请求头（浏览器 UA + x-opencode-session）由
    # `OpenCodeGoChatProvider` 负责补齐，配置层只管 key / 端点 / 模型。
    # ------------------------------------------------------------------
    opencode_go_api_key: str = ""
    opencode_go_base_url: str = "https://opencode.ai/inference/go/openai/v1"
    opencode_go_model: str = "deepseek-v4.1-flash"
    opencode_go_models: str = "deepseek-v4.1-flash"

    # ------------------------------------------------------------------
    # 本地模型（Ollama / LM Studio，OpenAI 兼容）
    #
    # 与 "local"（确定性模板兜底）不是一回事：这里真的连本机模型服务。
    # Ollama 默认监听 127.0.0.1:11434，且不校验 Authorization；
    # LM Studio 默认 1234 端口，把 base_url 改成 http://127.0.0.1:1234/v1 即可。
    #
    # 字段名刻意用 local_llm_*：Ollama 服务端本身会用 OLLAMA_MODELS 等环境变量，
    # 若这里也叫 ollama_models，会把「本地模型目录」误读成候选链。
    # ------------------------------------------------------------------
    local_llm_api_key: str = ""
    local_llm_base_url: str = "http://127.0.0.1:11434/v1"
    local_llm_model: str = "qwen2.5:7b"
    local_llm_models: str = "qwen2.5:7b,qwen2.5:14b,llama3.1:8b"

    # ------------------------------------------------------------------
    # ADR-2026-10-12 第 2 步：Writer / Assistant 双轨隔离（第 8 步再加 Distiller 第三轨）。
    #
    # 6 字段各自独立（provider / api_key / base_url / model / max_tokens / timeout），
    # 默认值来自 config/providers.yaml，env 可覆盖
    #（WRITER_* / ASSISTANT_* / DISTILLER_*）。
    #
    # Writer 字段默认空：工厂 get_provider_config("writer") 看到 provider 为空时，
    # 会委托给 get_llm_provider() 的原 Writer 单例（不复制构建逻辑），保证 b58c763
    # 的角色锁定 / 节拍约束 / KG 透传 / 提示词限长不被绕过。
    #
    # Assistant 字段默认 zhipu / glm-4-flash：永久免费不限 token、中文诊断稳，
    # 且与 Writer 默认 zhipu 共享渠道但**完全独立**的 api_key / timeout / max_tokens。
    # ------------------------------------------------------------------
    writer_provider: str = _WRITER_DEFAULTS.get("provider", "")
    writer_api_key: str = _WRITER_DEFAULTS.get("api_key", "")
    writer_base_url: str = _WRITER_DEFAULTS.get("base_url", "")
    writer_model: str = _WRITER_DEFAULTS.get("model", "")
    #: Writer 单次输出上限。默认值与 config/providers.yaml 的 writer.max_tokens
    #: 保持一致（2026-11-07 由 8192 提到 65536）：MiniMax M3.1-Flash-Preview 的
    #: reasoning_content 会先吃 max_tokens，32768 档实测出现整章 0 字正文。
    writer_max_tokens: int = int(_WRITER_DEFAULTS.get("max_tokens", 131072))
    #: 2026-11-14 由 120 提到 180，与流式 stream_timeout 同档：4000 字级单章
    #: 实测一次生成需 180s 上下，120s 的同步入口在长篇幅下必然读超时。
    writer_timeout: int = int(_WRITER_DEFAULTS.get("timeout", 180))
    #: 流式续写的读超时。此前写死在 provider 函数的默认参数里，换机器/换模型
    #: 只能改代码；现与 `writer_timeout` 成对配置（默认 180 = 现网值）。
    writer_stream_timeout: int = int(_WRITER_DEFAULTS.get("stream_timeout", 180))
    #: Writer 角色的思考档位（`_thinking_kwargs` 翻译成 provider 构造参数）。
    #: 空 = 走 `effective_thinking()` 的解析（MINIMAX_REASONING_EFFORT 老键 → high）。
    writer_thinking: str = ""
    #: 预算地板开关：on（默认）时不足 FLOOR_FULL(32768/300) 自动抬高；
    #: off 时严格按 `writer_max_tokens` / `writer_timeout` 执行，不做任何抬升。
    writer_budget_floor: bool = bool(_WRITER_DEFAULTS.get("budget_floor", True))
    #: 文风改写开关（生成三档预设会写这里）：极速档关闭、平衡/高质量档开启。
    #: 项目级 `projects.style_rewrite` 显式设置时以项目为准。
    style_rewrite: bool = True
    #: 文风改写的成本闸门：开 = 只在偏离参考书「严重」时才多花一次模型调用；
    #: 关 = 只要 `style_rewrite` 开就一律改写。判据见 `engine._rewrite_gate`。
    style_rewrite_gate: bool = True
    #: 改写这一步单独指定模型（空 = 与写手同一个 provider）。
    #: 2026-12-02：MiniMax 的 key 已不可用，清空默认值，改写直接用写手渠道；
    #: 渠道不认这个模型 / 没 key / 构建抛错时同样回落写手 provider。
    style_rewrite_model: str = ""
    #: 形态校正：把对白的组织方式掰到参考书自己的形态（逐单元分布带）。
    #: 实测提示层挪不动对白形态，只有事后改写能改。
    style_form_correction: bool = True
    #: 形态校正的做法：`merge` = 只做确定性并段（零模型调用）；
    #: `rewrite` = 并段后再调一次模型重写不达标段落。
    style_form_correction_mode: str = "merge"
    #: 引语补全：给连续对白段补「XX道：」这类引导语，直到声音归属进带。
    style_lead_in: bool = True
    #: 归属校正：把「说话人归属」的写法密度掰到参考书自己的（实测差 5 倍）。
    style_attribution_correction: bool = True
    #: 声纹检查 + 定向重写（2026-11-22）：归属校正后按角色统计台词，
    #: 发现「有角色只报信息 / 没有声纹 / 戏份过少」就再调一次模型，只改对白与
    #: 引出方式，不改情节。关掉只留检查报告、不花这次调用。
    voice_rewrite_enabled: bool = True
    #: 人物声纹卡一致性检查（2026-12-11）：把角色实际台词的句长/短句率/问句率
    #: 与参考书声纹卡对比，偏得离谱就写进 `_dialogue_voice_check` 的弱项，
    #: 由同一个定向重写修。关掉只保留原有的「没台词/台词平」检查。
    voice_card_consistency_enabled: bool = True
    #: 「主语＋把」定向改写（2026-12-01）：同一主语以「X把…」开头的叙述句
    #: 超过 `stylometry.SUBJECT_BA_ALERT_MIN` 次时，只改这些句子（换开头方式），
    #: 其余正文逐字不动。关掉只留告警、不花这次调用。
    subject_ba_rewrite_enabled: bool = True
    #: 节奏校正（2026-12-03）：正文与参考档案在「句长均值 / 句号密度 / 长句占比 /
    #: 省略号密度 / 感叹号密度」上偏差过大时，调一次模型**只调整句读与长短句**，
    #: 不改情节；按五项贴合度验收，不变好就保留原文。快速模式不跑。
    rhythm_rewrite_enabled: bool = True
    #: 章节复述闸门（2026-11-22）：写前把最近已落库章节列成「禁止重写」清单；
    #: 写后拿本章开头与前文做片段比对，判为复述就定向重写一次。
    #: 关掉则两道防线都不跑（只留历史质量留痕）。
    replay_guard_enabled: bool = True
    #: 省略号习惯校正：对白结尾省略号密度对齐参考书（机械改动，代价低）。
    style_ellipsis_correction: bool = True
    #: beat 插入：连续对白段开头补一句动作/神态叙述。默认关——它**新增**叙述，
    #: 是唯一会动情节信息量的一道，要显式开。
    style_beat_insert: bool = False
    #: 照搬门禁：正文与参考语料逐字重合超过阈值就必须改写，改不掉不落库。
    style_verbatim_gate: bool = True
    #: 照搬判定阈值（连续相同字数），与提示里写的一致。
    style_verbatim_threshold: int = 25
    #: 照搬回灌的最多改写次数（0 = 只判不改，超标直接判失败）。
    style_verbatim_max_rewrites: int = 2
    #: 非流式补全（重写轮走的 `complete_message`）的**总时长硬顶**，默认 960s。
    #:
    #: 2026-11-14 新增：`writer_timeout` 只是 socket 每次 recv 的空闲超时，不是
    #: 总时长——服务端慢速滴包会不断重置它，模型链 × 每模型 4 次重试还会把它乘
    #: 起来。第 16 章实测一次重写静默挂 19 分钟才被人工终止。这里给整条调用
    #: （含换模型、429 退避）一个硬截止。
    #:
    #: **本条只是极端兜底，挂起的主判据是吞吐速率**（provider 的
    #: `_RATE_FLOOR_BPS` / `_RATE_WINDOW_SECONDS`）：「每 1s 滴 1 字节」那种
    #: 假活响应在速率窗口内就会被判死，走不到这里。
    #:
    #: 为什么从 720 提到 960（= max×2）：11 章样本单次重写耗时 p50=294s、
    #: p90=464s、max=481s；但 720s（原「max×1.5」）在第 17 章掐断了一次
    #: 「慢但正常」的重写，终稿回落初稿、段均 19.4 违规——max 已经漂了，
    #: 不能再按 max×1.5 贴着取。960s 只用于兜住真正无响应的调用。
    writer_total_timeout: int = int(_WRITER_DEFAULTS.get("total_timeout", 960))
    #: Writer 路径的**首字节阶段**上限（秒）。默认 300。
    #:
    #: 为什么需要：`first_byte_timeout` 此前只有 KG 抽取会传（120s），Writer
    #: 路径是 None ⇒ 服务端「接了连接但一个字节都不给」时要等满
    #: `writer_total_timeout`（960s）才报错。2026-12-06 第 31 章实测：一次归属
    #: 校正的分块调用零字节挂满 961s，占整章 35 分钟里的 16 分钟（46%）。
    #:
    #: 为什么取 300：同日实测 high 档流式首正文 90–114s（`首正文=99056ms /
    #: 114342ms`），300s 有 2.6 倍余量，不会误杀「慢但正常」的调用；同时把
    #: 最坏挂起从 960s 压到 300s。
    #:
    #: 只约束**首字节之前**的等待；首字节到达后由 `_read_body` 的吞吐判据
    #: （`_RATE_FLOOR_BPS`）接管，慢速滴包仍会在一个窗口内被判死。
    writer_first_byte_timeout: int = int(
        _WRITER_DEFAULTS.get("first_byte_timeout", 300)
    )
    #: KG 批抽**专用**的单次 `complete_message` 总时长硬顶（秒）。默认 300。
    #:
    #: 为什么必须独立：KG 抽取复用了 writer 的 provider 单例，于是继承它的
    #: 960s 预算——而抽取是「1 段正文 → 一坨结构化 JSON」的小任务，实测
    #: `agent_runs #205` 连续 3 次各烧满 960s 才报 `The read operation timed out`，
    #: 整段失败耗时 48 分钟。抽取不该沿用长文生成的预算。
    #:
    #: 最坏总时长 = 外层 `RETRY_LIMIT + 1`（默认 3）× 本值 = 3 × 300s = 15 分钟；
    #: 首字节挂起则每次在 `kg_extract_first_byte_timeout` 内先暴露。
    #: 只影响 KG 批抽（`get_kg_extract_provider()`），**writer/正文生成不读它**。
    kg_extract_total_timeout: int = int(
        _KG_EXTRACT_DEFAULTS.get("total_timeout", 300)
    )
    #: KG 批抽**首字节阶段**上限（秒）。默认 120。
    #:
    #: 改造前首字节前直接用剩余总预算当 socket 超时（`provider.py` 的
    #: `urlopen(timeout=remaining)`），180s 的 `writer_timeout` 被完全绕过，
    #: 服务端一个字节都不给时要等整份预算耗尽才报错。抽取路径传本值后，
    #: 挂起在 2 分钟内就被判死，而不是拖到 5 分钟（总预算）或 16 分钟（旧 writer 预算）。
    #: None/0 = 沿用原行为（只受总预算约束）——writer 路径不传，行为不变。
    kg_extract_first_byte_timeout: int = int(
        _KG_EXTRACT_DEFAULTS.get("first_byte_timeout", 120)
    )
    #: KG 批抽**独立渠道**（可覆盖项，env `KG_EXTRACT_PROVIDER`）。
    #:
    #: - 空（默认）= 跟随主渠道 `llm_provider`，现有行为零变化；
    #: - `zhipu` = 抽取改走智谱：key / base_url 取 `zhipu_*`，模型链取库里
    #:   `llm.zhipu_models`（启动时由 `load_persisted_llm_config` 落进
    #:   `settings.zhipu_models`），预算仍用上面 300s / 120s；
    #: - 其它非空且不在 `KG_EXTRACT_CHANNELS` 内的值 = **配置错误**，Settings
    #:   构造时直接抛错（启动失败），不静默回退主渠道。
    #:
    #: 只影响 `get_kg_extract_provider()`；writer/正文生成不读本字段。
    kg_extract_provider: str = str(_KG_EXTRACT_DEFAULTS.get("provider", "") or "")
    #: KG 抽取的**自定义模型链**（逗号分隔，空 = 用所选渠道自己的链）。
    #:
    #: 为什么不直接写库里的 `llm.<channel>_models`：那条链是**主渠道共用**的，
    #: 抽取侧改它等于顺手改了写正文的候选链（违反「不改 writer 渠道与预算」）。
    #: 这里单独一槽，`get_kg_extract_provider()` 才会套用；Writer 完全不读。
    #: 由 `PUT /api/settings/llm` 的 `kg_extract.models` 写入并热生效。
    kg_extract_models: str = str(_KG_EXTRACT_DEFAULTS.get("models", "") or "")
    #: KG 抽取的**跨渠道兜底列表**（逗号分隔渠道名，按序尝试；默认空 = 关闭）。
    #:
    #: 为什么需要：渠道内的 `models` 链共用同一份 base_url / api_key，只能换
    #: model id；MiniMax 对抽取类请求整条挂死时，换 id 救不回来。这里让主渠道
    #: 在超时 / 连接错误 / 429 / 5xx 后切到另一渠道（自己的 key 与模型链）。
    #: 只有可用后备渠道时才包一层 `FallbackChannelProvider`；空列表 = 原路径。
    #: 未知渠道名或未配 key 的条目会写 `channel_skipped_no_key` 并跳过。
    #: env：`KG_EXTRACT_FALLBACK_PROVIDERS`。
    kg_extract_fallback_providers: str = str(
        _KG_EXTRACT_DEFAULTS.get("fallback_providers", "") or ""
    )
    #: 跨渠道兜底的**链级预算**（秒），主渠道 + 后备渠道共享，默认 300。
    #:
    #: 每个渠道拿到「链剩余额度」与自身 `kg_extract_total_timeout` 的较小值，
    #: 所以整批最坏仍是 `(RETRY_LIMIT + 1) × 300s ≈ 15 分钟`，不会叠加成 3×600。
    #: env：`KG_EXTRACT_FALLBACK_CHAIN_TIMEOUT`。
    kg_extract_fallback_chain_timeout: int = int(
        _KG_EXTRACT_DEFAULTS.get("fallback_chain_timeout", 300)
    )
    #: 重写允许的字数上浮比例，默认 8%。**手写值，不是档案推导**：来源是第 4 章
    #: 实测（2,987→2,868 汉字，段均 23.2→24.8）——修碎段要给短对白补神态/动作，
    #: 必然增字。它只防借补写无限膨胀，不是篇幅预算；篇幅上限由 `length_limits`
    #: （generation_length × 1.2）决定。
    rewrite_growth_allowance: float = 0.08
    #: 重写「跑飞」回退阈值，默认 16%（= 上浮比例的 2 倍）。同样是**手写值，
    #: 不是档案推导**，来源与上一条相同；只用于整轮回退，不写进提示词。
    rewrite_growth_reject_ratio: float = 0.16
    #: 重写轮数上限（**调度项**，不改任何闸门判据/阈值/违规项定义）。
    #: 2026-12-01 用户要求「不再限制调用次数」：抬到 999（视为不限制）；
    #: `rewrite_stop_without_gain` 仍会在没有可测改善时提前停止。
    rewrite_max_rounds: int = 999
    #: 一轮重写没有带来可测改善时，是否停止后续重写轮（默认 True）。
    #: 「可测改善」只读既有闸门输出：从不过变为通过，或剩余问题条数严格减少。
    #: 设为 False 可回退到旧的「跑满 rewrite_max_rounds」调度。
    rewrite_stop_without_gain: bool = True
    #: 初稿已超字数硬上限时，是否跳过整章重写、直接走压缩（默认 True）。
    #: 依据：2026-11-15 第 23–32 章报告——超长章的重写轮净收益为负
    #: （第 24 章两轮净 −4 字仍超限，第 23 章两轮全丢），压缩才是有效手段。
    #: 设为 False 可回退「先重写、仍超再压缩」的旧调度。
    rewrite_skip_oversize: bool = True
    #: 初稿候选池大小。1 保持单次生成，2–8 才启用多稿排序；候选只在初稿
    #: 阶段额外调用模型，后续校正链仍只处理胜出的那一稿。
    #: 默认关闭以保持旧项目的延迟与成本，设置 `CANDIDATE_POOL_SIZE=3`
    #: 可启用 Best-of-N 择优。
    candidate_pool_size: int = Field(default=1, ge=1, le=8)
    candidate_review_enabled: bool = False
    #: 初稿补完轮数上限（**调度项**）。2026-12-01 抬到 999（视为不限制）；
    #: 补完到目标字数即停，不会无限补写。
    draft_completion_max_rounds: int = 999
    #: 初稿提示里的字数下限占目标字数的比例（**只影响提示措辞**，不改任何闸门）。
    #: None（默认）= 取 `_archive_rhythm()` 推出的 `completion_min_ratio`，
    #: 即与补完触发线**同一条线**（本项目第 32 章为 0.826 → 4000×0.826=3304 字）；
    #: 旧行为是写死 `max_chars × 0.8`（3200 字，比触发线低 104 字，模型按提示
    #: 写 3200 仍会被判偏短），所以**默认值不等于旧行为**。设 0.8 可退回旧口径。
    draft_prompt_min_ratio: float | None = None
    #: 卷长（章）的**退回值**：优先从项目大纲的卷结构解析，解析不到才用这里。
    #: 默认 14 是本书卷 1 的章数；换项目且大纲无卷标记时必须改。
    volume_chapters: int = 14
    #: `极短纯对白段占比` 上限的**退回值**（v10）：正常路径由参考档案的
    #: 「非零章 p90」现推，换参考书自动重推；只有参考书里该指标全为 0
    #: （推不出非零章分位）时才用这里。留空表示不设配置覆盖，退回常量表
    #: （0.0，即旧口径），并由 `gate_limits.fallback_used/fallback_reason` 留痕。
    ultra_short_dialogue_max_ratio: float | None = None
    #: **短篇**的 `极短纯对白段占比` 上限（2026-11-25）。短篇不走确定性并段
    #: （`allow_dialogue_merge=False`），闸门却仍按「整段只有引号且 ≤4 字」判；
    #: 无参考书时退回常量 p90=0，等于每篇必挂一项（真机 11.5% / 14.4% 都判不过）。
    #: 短篇改用这个上限（与参考书值取较大者）；serial 不受影响。None = 不放宽。
    short_ultra_short_dialogue_max_ratio: float | None = 0.2
    #: 草稿模式「AI 行内补全」单次默认字数上限（2026-11-26）。
    #: 默认 60 字 ≈ 1–2 行：补全是**接着作者这句话写完**，不是代写一整段。
    #: 前端可传更小的值，但不能超过这里。
    draft_ghost_max_chars: int = 60
    #: 选定参考语料后**自动排队提炼**（2026-11-29）。
    #:
    #: 此前必须手动点「开始提炼」，不点则 `style_narrative` 整块为空 ——
    #: 用户投喂了语料却一个字都没进提示词，这是「学不到」最直接的原因。
    #:
    #: 默认开：只在「项目从无参考语料变成有参考语料」时触发一次，且走
    #: `find_active_run` 并发防重 + 缓存命中预测，不会重复烧钱。
    #: 关掉后回到旧行为（必须手动点）。
    auto_distill_on_reference: bool = True
    #: 蒸馏**完成后自动跑一次维度发现**（2026-12-07）。
    #:
    #: 用户口径：「蒸馏之前助理 agent 可以派发调查任务给蒸馏 agent…蒸馏出蒸馏维度」，
    #: 以及「加自动发现钩子」。默认开：蒸馏成功 → 读少量语料发现新维度 → 落候选账本
    #: （只落候选，不自动采纳；采纳仍要人/agent 显式决定）。
    #: 失败只记日志，绝不影响已成功的蒸馏。env: AUTO_DISCOVER_DIMENSIONS。
    auto_discover_dimensions: bool = True
    #: 叙事蒸馏**成功后自动排一个镜头档案任务**（2026-12-12，kind=narrative_lens）。
    #:
    #: 镜头档案是自进化闭环的数据来源：注入后按闸门结果更新 usage/win_rate，
    #: 持续低胜率的镜头自动 retired。默认开；快速档只验证管线不跑镜头；
    #: 镜头指纹命中（参考书集合 + 版本未变）不重复烧。失败只记日志。
    #: env: AUTO_LENS_DISTILL。
    auto_lens_distill: bool = True
    #: 叙事蒸馏**成功后自动为新档案建检索卡片索引**（2026-12-12）。
    #:
    #: 生成侧的【目录骨架】块依赖 `catalog_store` 里的卡表；新蒸馏档案不建卡
    #: 会降级成「无骨架」，日志报 `CatalogNotBuilt`。建卡是纯本地计算（不调模型），
    #: 失败只记日志，不影响已成功的蒸馏。env: AUTO_BUILD_CATALOG。
    auto_build_catalog: bool = True
    #: 语料入库后自动跑「故事底图 → 场景类型 → 维度发现/验证/采纳 → 规则卡 →
    #: 空场景补卡」。后台任务执行，不阻塞上传；同一 content_hash 不重复跑。
    #: env: AUTO_PROCESS_CORPUS。
    auto_process_corpus: bool = True
    #: 蒸馏**开始前自动跑一次调查**（2026-12-07）：统计语料特征 + 一次模型归纳，
    #: 结论写进 `distill_runs.investigation_json` 留痕，不阻断蒸馏。
    #: env: DISTILL_INVESTIGATION。
    distill_investigation: bool = True
    #: `对白字占比` 参考线（p25/p50/p75）的**退回值**（v12，非判罚）：正常路径由
    #: 参考档案的章级分位现推，换参考书自动重推；只有无参考书/有效章不足时
    #: 才用这里。留空表示不设配置覆盖，退回常量表
    #: `ARCHIVE_CHAPTER_PERCENTILES["对白字占比"]`，并由
    #: `gate_limits.fallback_used/fallback_reason` 留痕。
    dialogue_ratio_reference: list[float] | None = None
    #: `句长均值` 参考线（p10/p50/p90）的**退回值**（v13，非判罚）：正常路径由
    #: 参考档案的卷级分位现推，换参考书自动重推；只有无参考书/有效卷不足时
    #: 才用这里。留空表示不设配置覆盖，退回常量表
    #: `ARCHIVE_CHAPTER_PERCENTILES["句长均值"]`，并沿用 `fallback_used` 留痕。
    sentence_length_reference: list[float] | None = None
    #: `短句占比` / `长句占比` 参考（p10/p50/p90）的**退回值**（v14，非判罚）：
    #: 正常路径由参考档案的卷口径分位现推，换参考书自动重推；只有无参考书/
    #: 有效卷不足时才用这里，留空退回块级常量表并沿用 `fallback_used` 留痕。
    short_sentence_ratio_reference: list[float] | None = None
    long_sentence_ratio_reference: list[float] | None = None
    #: 对白句类配比的**退回值**（v14，非判罚），依序为
    #: [陈述句 p50, 问句 p25, 问句 p90, 感叹句首个非零分位, 叹词起头首个非零分位]。
    #: 正常路径由参考书**章级**分位现推。
    dialogue_mix_reference: list[float] | None = None
    #: 角色名提取里「泛称/无名」词表的**退回值**（v14）。此前是代码常量
    #: `_VOICE_GENERIC_MARKERS`；这组词无法由参考书频次分位生成（频次分不出
    #: 「泛称」与「高频主角」），故降级为配置项。留空用原常量表。
    voice_generic_markers: list[str] | None = None
    #: 初稿被 `finish_reason=length` 截断后，**优先重生成**的次数（v15）。
    #: 默认 1：一次足以区分「偶发截断」与「稳定撞 max_tokens 硬顶」；设 0 即
    #: 直接降级为「压缩断头稿」并在 `quality_json.truncation` 留痕。
    #: 与档案无关（供给侧行为），所以是配置项而不是分位推导。
    truncation_regen_attempts: int = 1
    #: 结构约束检测（v15）：`report` 只告警落库 / `block` 阻断落库。
    #: 检测口径全部来自 `project.outline` 与角色卡，不含任何写死的词表。
    structure_guard_mode: str = "report"
    #: 连续性守卫（2026-12）：人物关系/金额/物件/规则/时空的跨章台账。
    #: `report` 只写 `quality_json.continuity_check`，不改正文、不阻断；
    #: `rewrite` 命中 high 先做定向改写（只改冲突句），仍有 high 才阻断落库；
    #: `block` 不做模型改写，命中 high 直接阻断。
    continuity_guard_enabled: bool = True
    world_state_enabled: bool = True
    scene_rehearsal_enabled: bool = True
    # 三项独立的模型增量预算。允许建议不代表允许执行，合演仍需作者逐章确认。
    chapter_state_enabled: bool = True
    ensemble_proposals_enabled: bool = True
    opening_seeds_enabled: bool = True
    world_memory_enabled: bool = True
    recall_revision_enabled: bool = True
    recall_revision_candidates: int = Field(default=4, ge=1, le=4)
    continuity_guard_prompt_enabled: bool = True
    continuity_guard_mode: str = "rewrite"  # report | rewrite | block
    #: 硬连续性冲突（high）在 rewrite 后仍未消除时怎么处置（Round69）：
    #: - `block`（默认，沿用旧行为）：抛 `ContinuityBlocked`，本章不落库；
    #: - `downgrade`：保存正文，把 `quality_json.continuity_guard.downgraded`
    #:   置 true，供人工复核/后续修订；长跑不再因为一次时间倒退丢掉整章。
    #: 只对 `_apply_continuity_guard` 的最终 high 生效；`mode=report` 不受影响。
    continuity_hard_conflict_policy: str = "block"  # block | downgrade
    #: 新引擎优先（Phase 1 灰度）：开启且项目参考书达到 corpus_engine_ready 时，
    #: 生成预检与旧档案块让位给新引擎（即使项目还留着旧 style_narrative）。
    #: 默认 false = 旧行为逐字节不变；只在「书 pipeline done + 新卡」的项目生效。
    prefer_corpus_engine: bool = False
    #: 旧蒸馏引擎冻结（Phase 3）：开启后旧写入口（distill/resume/build-narrative/
    #: 人物模板/旧文风库应用/旧 persona 写/旧返修）返回 409；历史产物仍可读。
    #: 默认 false = 旧行为不变；只在灰度环境/真实 .env 打开。
    legacy_engine_frozen: bool = False
    #: 跨章审校「拿不到可验证结论」时是否降级放行（2026-12-30，Round47）。
    #:
    #: 背景：`plot_fulfillment._compare` 的引文定位失败/模型 invalid_response
    #: 会让 `comparison_incomplete` 一路抛 `ComparisonIncomplete`，结果是**整章
    #: 不保存**（实测连续 5 章踩 1 次，约 20%）。审校未完成 ≠ 已确认冲突；
    #: 与「终稿复核未完成直接放行」同一口径：默认降级为「记录 + 放行」，
    #: 仅在 `report` 里留 `continuity_unconfirmed`，不丢正文。
    #: 非可重试错误（预算超限 / HTTP 4xx）仍按原逻辑阻断。
    continuity_incomplete_degrade: bool = True
    #: 章节合同写后验收（Round 12）：审计失败/证据不实时的自动返修闭环（Round 13）。
    #: 只对「有可执行章节合同且触发验收」的章节生效；无合同零调用。
    #: 返修 = 把 must_not / required_change / 不可逆状态 / 终章门的阻断证据回灌给定向重写，
    #: 再复验；最多 N 轮，保留阻断最少的候选稿（通过则立即停）。
    authorial_contract_repair_enabled: bool = True
    authorial_contract_repair_rounds: int = Field(default=2, ge=0, le=3)
    #: 审计调用遇到网络/非法 JSON 时的总尝试次数（含首次）。
    authorial_contract_audit_attempts: int = Field(default=3, ge=1, le=5)
    #: 审计返回的 evidence 在正文中定位不到时，追加一次“证据定位修复”重问（不改正文）。
    authorial_contract_evidence_repair_enabled: bool = True
    #: Round 18：终章最后动作完成后允许的极短收束余韵（去掉空白/引号后的字符数）。
    #: 30 字以内（如“车门开了，她抬脚上去。”）且不引入新事件/新人物/新谜团才可由审计判 passed；
    #: 更长的后续场景、对话或主题总结仍须 failed/uncertain。
    authorial_ending_afterglow_chars: int = Field(default=30, ge=0, le=120)
    #: 每个被选焦点锚点在本章正文中的出现上限（审计算 mention_count；超出标记 overused）。
    authorial_motif_cap: int = Field(default=4, ge=1, le=12)
    #: 同一书级/卷级焦点在最近 N 章最多被选入几次（超过则该章省略，窗口上限）。
    authorial_motif_window: int = Field(default=4, ge=2, le=12)
    authorial_motif_window_max: int = Field(default=2, ge=1, le=6)
    #: Round 15：对白自然度/人机感审计（格言、主题代言、声口趋同、热梗、过满解释）。
    #: 只对启用章节合同的 B 类生成生效；旧 raw 审计缺字段时默认通过（向后兼容）。
    authorial_dialogue_quality_enabled: bool = True
    #: 允许的 high 级对白问题数；默认 0（发现 1 条高置信度格言/主题代言即阻断并触发返修）。
    authorial_dialogue_max_high_issues: int = Field(default=0, ge=0, le=5)
    #: 去 AI 味定向改写（2026-12）：`report` 只记录标记句；`rewrite` 命中后
    #: 只改被标记的句子（删除优先），失败保留原稿。只有命中规则数达到
    #: `deslop_min_hits` 才触发，避免每章都多烧一次模型调用。
    deslop_enabled: bool = True
    deslop_mode: str = "rewrite"  # report | rewrite
    deslop_min_hits: int = 3
    #: 整章重写的触发面（2026-12-30 用户口径）：`style_gate` 门禁失败与
    #: AI 腔/规则库命中**默认只记录**，不再触发整章重写。实测整章重写会把
    #: 「本来读着不像 AI」的稿子改平、改出 AI 味；结构项（段数/极短纯对白/
    #: 对白占比）已有确定性后处理兜底（补段、并段、定向补对白），不需要为
    #: 排版指标重写整章。需要恢复旧行为时设为 True。
    rewrite_on_style_gate: bool = False
    rewrite_on_ai_flavor: bool = False
    #: 「看着/盯着/看了一眼」全章硬上限；超过就强制触发定向改写。
    deslop_gaze_max: int = 6
    #: 检出即重写的最多轮数（Q1 定稿 3，可配 1–5）。第 3 轮仍不收敛通常说明
    #: 护栏与规则冲突（字数下限 92% / 段数 ±10%），继续重试只是重复烧钱。
    deslop_max_rounds: int = Field(default=3, ge=1, le=5)
    #: 单段重写的 token 上限（Q2）。按 max_chars 折算：约 2.2 token/字 + 标记句开销。
    #: ⚠️ 它只是「超限即停手」的闸，**不**决定 provider 的 `max_tokens`（那是
    #: `deslop_guard.deslop_rewrite_once` 里的 131072 硬编码，改造前既有）。
    #: 所以把这个值调小，表现是**整段不重写**，不是「按上限重写」。
    deslop_max_tokens_per_segment: int = Field(default=131072, ge=4096, le=262144)
    #: 单轮 AI 味总分下降不足此比例即停手（边际收益衰减）。
    deslop_min_gain_ratio: float = Field(default=0.10, ge=0.0, le=1.0)
    #: `report` 模式下**单独升级为阻断**的结构 reason code（默认空 = 只报告）。
    #: 支持的 code：`outline_missing`（章纲缺失）、`premature_material`（越章材料）、
    #: `character_early`（角色提前出场）、`beat_missing` / `beat_fallback_low`、
    #: `gender_mismatch`。`structure_guard_mode="block"` 时忽略本项、全量阻断。
    structure_block_reasons: list[str] | None = None
    #: 规划就绪闸（P0）：`report` 只在预检/回执里暴露规划缺口；
    #: `block` 让生成入口在「规划失败或仍是占位节点」时直接 409
    #: `needs_planning`，避免拿空节点继续写。重试入口是
    #: `POST /api/projects/{id}/timeline/plan`。
    planning_guard_mode: str = "report"
    #: 本章情节点「覆盖」判据：该事件的中文二元组有这么多比例出现在正文里。
    #: 条数不足 `structure_beat_min_units` 时，同一阈值改判「本章大纲独有词
    #: 三元组覆盖率」（`basis=fallback_term_coverage`），并与其他项同权进入
    #: `blocking_reasons`；`report` 模式仍只判不拦。
    #: **待验证**：0.34 是退回值（无档案可推，取「同义改写容忍度约三分之一」的
    #: 起点），没有经过样本校准，不是推导值。
    structure_beat_min_coverage: float = 0.34
    #: 情节点切分后至少要有这么多条，覆盖率才有区分度（不足时 1/1 恒 1.00）。
    #: 不足时**不跳过**，改用 `fallback_term_coverage` 作正式判据。
    #: **待验证**：3 是退回值——少于 3 条时覆盖率只剩 0/0.5/1 这种量级，
    #: 不具区分度；条数阈值本身未按样本校准，改了要重跑回放报告。
    structure_beat_min_units: int = 3
    #: 越章材料只查当前章之后的这么多章；超出的章不参与差集（太远易误报）。
    #: **待验证**：3 是退回值，只用来压住远端章的同词噪声，未经样本校准。
    structure_premature_lookahead: int = 3
    #: 越章材料命中的章节数超过它才判阻断（默认 3 = 四章全越才拦）。
    #: **待验证**：3 是退回值，目的是先只抓「大面积搬运后续材料」，未校准。
    structure_premature_max_hits: int = 3
    #: 性别不一致的条数超过它才判阻断（默认 0 = 一条都不许）。
    #: 该值不待验证：检测口径只认「同小句内明确性别断言词」，一条即硬冲突。
    structure_gender_max_mismatches: int = 0
    #: 名字前后多少字符内找「明确性别断言词」作为该角色的一致性证据。
    #: **待验证**：12 字是退回值（约一个小句），未按真实误报率校准。
    structure_gender_window: int = 12
    #: 逐章推进台账（v1）：角色阵容停滞 / 属性零变化 / 章间断档。
    #: **只判不拦**：台账只出报告，不改 `passed`、不进 `violations`。
    #: 各字段为 `None` 时用 `app.generation.progress_ledger.DEFAULTS` 的兜底值，
    #: 避免同一阈值在两处各写一遍。所有数值均「待验证」，口径见该模块文档。
    progress_ledger_enabled: bool = True
    # 普通模式下每个连续单章额外调用一次当前写作模型，快速模式不调用。
    plot_progress_enabled: bool = True
    plot_design_enabled: bool = True
    # 正常写作时做文学构思和终稿细读。快速模式和局部补丁不增加请求。
    literary_editor_enabled: bool = True
    character_agency_enabled: bool = True
    character_memory_enabled: bool = True
    plot_fulfillment_enabled: bool = True
    plan_progress_enabled: bool = True
    plan_replanning_enabled: bool = True
    progress_ledger_cast_overlap_high: float | None = None
    progress_ledger_cast_core_max: int | None = None
    progress_ledger_cast_stagnant_chapters: int | None = None
    progress_ledger_attr_stale_chapters: int | None = None
    progress_ledger_head_paragraphs: int | None = None
    progress_ledger_tail_paragraphs: int | None = None
    progress_ledger_question_tail_paragraphs: int | None = None
    progress_ledger_question_top: int | None = None
    progress_ledger_question_overlap: float | None = None
    progress_ledger_time_jump_min_days: int | None = None
    progress_ledger_window_chapters: int | None = None
    #: 连续多少章发生在同一夜就要求「时间推进/硬进展」。默认 4：一夜写四章
    #: 已是网文节奏上限，再拖就会让读者觉得「还在开头」。
    progress_ledger_same_night_chapters: int | None = None
    #: 连续多少章「章末抛新问题、不回答旧问题」就要求结算一个问题。默认 3。
    progress_ledger_question_debt_chapters: int | None = None
    #: 连通性探测（设置页「测试连接」）用的超时：同步 120 / 流式 180，
    #: 与旧 `build_provider` 默认值逐秒一致，env 可覆盖（LLM_PROBE_TIMEOUT）。
    llm_probe_timeout: int = 120
    llm_stream_timeout: int = 180

    assistant_provider: str = _ASSISTANT_DEFAULTS.get("provider", "zhipu")
    assistant_api_key: str = _ASSISTANT_DEFAULTS.get("api_key", "")
    assistant_base_url: str = _ASSISTANT_DEFAULTS.get("base_url", "")
    assistant_model: str = _ASSISTANT_DEFAULTS.get("model", "glm-4-flash")
    assistant_max_tokens: int = int(_ASSISTANT_DEFAULTS.get("max_tokens", 131072))
    assistant_timeout: int = int(_ASSISTANT_DEFAULTS.get("timeout", 60))
    #: 助手问答的工具循环步数上限（含最后一次强制文字收尾）。
    #: 2026-12-01 用户要求「不再限制调用次数」：抬到 999（视为不限制）。
    #: 整轮墙钟预算仍是 120s，不会无限拖长。env: ASSISTANT_QA_MAX_TOOL_STEPS。
    assistant_qa_max_tool_steps: int = 999
    #: 向导规划器：由模型决定「下一步问什么、什么顺序」。
    #: off = 只走现有确定性序列；on = 模型规划路线，失败/超时自动回落。
    #: env: WIZARD_PLANNER_MODE。
    wizard_planner_mode: str = "on"
    #: 每会话最多让模型规划几次（work_type / corpus / genre / outline 答完后触发）。
    #: 2026-12-01 用户要求「不再限制调用次数」：抬到 999（视为不限制）。
    #: env: WIZARD_PLANNER_MAX_CALLS。
    wizard_planner_max_calls: int = 999
    #: 单次规划的校验重试次数（复用 `model_json` 的失败回灌重试）。
    #: env: WIZARD_PLANNER_ATTEMPTS。
    wizard_planner_attempts: int = 2
    #: 流派方法包**自动调研**（2026-12-01）：题材答完时若内置包与已启用自定义包
    #: 都没有关键词命中该流派，后台自动联网研究并生成一份草稿，在对话里提示
    #: 「一键启用」。关掉则只能去「项目资产 → 流派方法包」手动研究。
    #: env: GENRE_PACK_AUTO_RESEARCH。
    genre_pack_auto_research: bool = True
    #: 写正文后质量不达标时再补一次调研（同一流派只补一次，避免反复烧模型）。
    #: env: GENRE_PACK_RESEARCH_ON_QUALITY。
    genre_pack_research_on_quality: bool = True
    #: Assistant 角色的思考档位（空 = 走 `effective_thinking()` 解析）。
    assistant_thinking: str = ""
    #: 预算地板开关（默认 on）：不足 FLOOR_FULL(32768/300) 自动抬高；off 严格按用户值。
    assistant_budget_floor: bool = bool(_ASSISTANT_DEFAULTS.get("budget_floor", True))
    #: 实测**不可用**于 function calling 的模型名单（逗号分隔，env 可覆盖）。
    #:
    #: 来源：2026-11-14 最小探针（`<temp>\tool_probe\probe*.py`，同一套线上渠道
    #: 配置，四段请求：控制组 / tool_choice=auto / required / 工具结果回传）。
    #: `glm-z1-flash`：auto 下 `finish_reason=length`（预算全被 `<think>` 吃掉）；
    #: `max_tokens=4096 + tool_choice=required` 时 `finish_reason=tool_calls` 但
    #: `tool_calls=[]`、content 673 字——**finish_reason 会撒谎**，所以按模型名
    #: 直接排除，而不是运行时探测。
    #: 注意：`glm-4.6` / `glm-4.5-air` 当时因账号欠额（HTTP 429 / code 1113）
    #: 无法验证，**不**列入本名单（它们不是「实测不支持」）。
    assistant_tools_unsupported_models: str = str(
        _ASSISTANT_DEFAULTS.get("tools_unsupported_models", "glm-z1-flash")
    )

    # ---- 蒸馏模型（Distiller，第 3 个角色）----
    # 用途：**文风档案抽取**（把参考语料压成可注入的文风特征），与
    # NarrativeTier 的「蒸馏档位」（full / balanced / fast，采样与计算档位）
    # 不是一回事——档位决定「抽多细」，本角色决定「用哪个模型抽」。
    # 它是长任务（一次要读几十段语料），所以默认 timeout 明显大于 Assistant。
    distiller_provider: str = _DISTILLER_DEFAULTS.get("provider", "zhipu")
    distiller_api_key: str = _DISTILLER_DEFAULTS.get("api_key", "")
    distiller_base_url: str = _DISTILLER_DEFAULTS.get("base_url", "")
    distiller_model: str = _DISTILLER_DEFAULTS.get("model", "glm-4-flash")
    #: 蒸馏每次 LLM 调用的输出上限。
    #:
    #: 2026-10-19 从 2048 提到 8192。2048 会让叙事规则 JSON 被拦腰截断
    #: （智谱 finish_reason=length），截断的 JSON 解析失败 → 该块所有维度归零，
    #: 表现为 rejected 计数暴涨（网文参考书乙 990 章实测 rejected=740）。
    #: 2026-11-07 KG 抽取链路从 8192 提到 32768：30 章三路对照中 deepseek 有 16 章
    #: 在 8192 触顶、qwen 30/30 章触顶并有一章整章失败；单章 completion 峰值 32,805
    #: token、输出文本最长 13,782 字，reasoning 占 completion 的 71%；32768 给
    #: reasoning 留出余量，调大后两路截断归零。
    #: 兜底值与 config/providers.yaml 的 distiller.max_tokens 保持一致。
    distiller_max_tokens: int = int(_DISTILLER_DEFAULTS.get("max_tokens", 131072))
    distiller_timeout: int = int(_DISTILLER_DEFAULTS.get("timeout", 180))
    #: Distiller 角色的思考档位（空 = 走 `effective_thinking()` 解析）。
    distiller_thinking: str = ""
    #: 预算地板开关（默认 on）：不足 FLOOR_FULL(32768/300) 自动抬高；off 严格按用户值。
    distiller_budget_floor: bool = bool(_DISTILLER_DEFAULTS.get("budget_floor", True))

    # ------------------------------------------------------------------
    # 联网搜索（Phase 1：Tavily）
    #
    # 这些字段是 .env 兜底；模型设置页写入的 `web_search.*` AppSetting
    # 优先级更高（见 app/web_search/service.py 的 load_config）。
    # ------------------------------------------------------------------
    web_search_enabled: bool = False
    web_search_provider: str = ""
    web_search_api_key: str = ""
    web_search_base_url: str = "https://api.tavily.com"
    web_search_max_results: int = 30
    web_search_timeout: int = 8
    web_search_safe_search: bool = True
    # 正文 Writer 写前研究默认关闭。开启后每次正文生成会做一次轻量摘要检索，
    # 结果仅作为只读外部资料注入，不改变本地作品事实。
    web_search_writer_enabled: bool = False

    # ------------------------------------------------------------------
    # 量级与体系护栏（power_guard，独立区块）
    #
    # 默认开，但只做与体系类型匹配的检查；关闭后退回改造前的单判据
    # （realm_regression）行为。
    # ------------------------------------------------------------------
    power_guard_enabled: bool = True

    # ------------------------------------------------------------------
    # 阶段 A · 私有化交付（全部默认关闭/留空）
    #
    # 这一组字段的默认值就是「改造前的行为」：不设 APP_PASSWORD 时没有任何
    # 鉴权（5510 条既有断言按原样跑）；不设 APP_SECRET_KEY 时密钥明文落库；
    # 不设 STATIC_DIR / BACKUP_DIR 时走原来的路径。开了才生效，不是「默认收紧」。
    # ------------------------------------------------------------------
    #: 站点口令。**留空 = 不启用登录门锁**（默认）。非空时必须 ≥8 字符，
    #: 否则 Settings 构造即抛错（启动期 fail fast，不留「设了个弱口令」的中间态）。
    app_password: str = ""
    #: 密钥静态加密口令（Fernet）。**留空 = 明文落库**（默认，与改造前一致）。
    #: 一旦设过并写入了 `enc:v1:` 密文，就**不能再清空/更换**——清空后密文解不开，
    #: 已存 key 会读成空并在 /healthz 的 secrets_unreadable 上报警（见 docs/DEPLOY.md）。
    app_secret_key: str = ""
    #: 会话有效期（小时），默认 12。
    app_session_ttl_hours: int = 12
    #: 会话 cookie 是否强制带 `Secure`（https 反代下 server 侧通常已自动带，
    #: 但反代没传 X-Forwarded-Proto 时靠这个兜住）。内网 http 部署保持 False。
    app_cookie_secure: bool = False
    #: 允许跨站携带 cookie 的来源（逗号分隔，如 `https://novel.example.com`）。
    #: **留空 = 不放开跨站（同源）**——同源托管时浏览器根本不发跨站请求。
    app_cors_origins: str = ""
    #: 构建标识（镜像里由 `docker build --build-arg BUILD_ID=` 注入）。
    #: 留空 → 回落 `git rev-parse --short HEAD` → 再回落 "unknown"。
    build_id: str = ""
    #: 前端构建产物目录（同源托管用）。留空 → 仓库根 `frontend/dist`（不存在就不挂）。
    static_dir: str = ""
    #: 备份目录。留空 → 仓库 `experiments/diagnostics/backups`（改造前的路径）。
    backup_dir: str = ""
    #: 阶段 B · 成本看板：把 UTC 时刻换算成「本地日期」的时区偏移（小时）。
    #: 影响按日/按月的成本聚合与预算「今天/本月」的重置时刻。默认 8（东八区），
    #: 作者不在东八区时用环境变量 `USAGE_UTC_OFFSET_HOURS` 调（如 -5 / 5.5）。
    usage_utc_offset_hours: float = 8.0

    @field_validator("app_password")
    @classmethod
    def _validate_app_password(cls, value: str) -> str:
        """口令非空但太短 = 配置错误，启动即失败（不静默启用一个弱口令）。"""
        raw = value or ""
        if raw and len(raw) < 8:
            raise ValueError(
                "APP_PASSWORD 至少 8 个字符（留空 = 不启用登录门锁）。"
            )
        return raw

    def _legacy_channel_field(self, provider: str, field: str) -> str:
        """按渠道名取 legacy 字段值（Assistant / Distiller 的 api_key / base_url 回退用）。

        Args:
            provider: 渠道名（zhipu / openrouter / siliconflow / minimax / dashscope / openai）。
            field: 'api_key' 或 'base_url'。

        Returns:
            对应 legacy 字段的字符串值。渠道名未知（或空）时返回空串——让
            build_assistant_provider() 继续走 LocalFallback 降级，绝不抛错。
        """
        key_field, url_field = _LEGACY_CHANNEL_FIELDS.get((provider or "").strip().lower(), ("", ""))
        name = key_field if field == "api_key" else url_field
        if not name:
            return ""
        value = getattr(self, name, "")
        return str(value or "").strip()

    @field_validator("kg_extract_provider")
    @classmethod
    def _validate_kg_extract_provider(cls, value: str) -> str:
        """未知渠道值 = 配置错误，启动即失败（绝不静默回退主渠道）。

        空串是默认值（跟随主渠道），必须放行；大小写不敏感，但保留原值
        不做小写化——工厂侧统一 `.strip().lower()` 后再比对。
        """
        raw = (value or "").strip()
        if raw.lower() not in KG_EXTRACT_CHANNELS | {""}:
            allowed = "、".join(sorted(KG_EXTRACT_CHANNELS))
            raise ValueError(
                f"kg_extract.provider={value!r} 不是已知渠道（可选：空 = 跟随主渠道，"
                f"或 {allowed}）。不会静默回退到主渠道。"
            )
        return raw

    @property
    def openrouter_model_list(self) -> list[str]:
        """解析候选模型链：去空、去重、保序。"""
        return self._dedup_models(self.openrouter_models)

    @property
    def zhipu_model_list(self) -> list[str]:
        return self._dedup_models(self.zhipu_models)

    @property
    def siliconflow_model_list(self) -> list[str]:
        return self._dedup_models(self.siliconflow_models)

    @property
    def minimax_model_list(self) -> list[str]:
        return self._dedup_models(self.minimax_models)

    @property
    def dashscope_model_list(self) -> list[str]:
        return self._dedup_models(self.dashscope_models)

    @property
    def openai_model_list(self) -> list[str]:
        """通用 OpenAI 兼容渠道的候选链。"""
        return self._dedup_models(self.openai_models)

    @property
    def command_code_model_list(self) -> list[str]:
        return self._dedup_models(self.command_code_models)

    @property
    def opencode_go_model_list(self) -> list[str]:
        return self._dedup_models(self.opencode_go_models)

    @property
    def ollama_model_list(self) -> list[str]:
        return self._dedup_models(self.local_llm_models)

    @staticmethod
    def _dedup_models(csv: str) -> list[str]:
        seen: list[str] = []
        for m in csv.split(","):
            m = m.strip()
            if m and m not in seen:
                seen.append(m)
        return seen

    # ------------------------------------------------------------------
    # 按 role 返回 6 字段独立 config 的工厂（ADR-2026-10-12 第 2 步 / 第 5 步第 1 步）。
    # ------------------------------------------------------------------
    def effective_thinking(self, role: str, provider: str = "") -> str:
        """解析某个角色**当前生效**的思考档位（空串已不可能：总有默认）。

        优先级：角色显式值 > `minimax_reasoning_effort`（仅 minimax 渠道的老键）
        > `DEFAULT_THINKING`（high）。

        `provider` 留空时按角色推断实际渠道：writer 看 `writer_provider`，
        为空则回落到它委托的 legacy 渠道 `llm_provider`；其余角色看 `<role>_provider`。
        """
        from app.llm.thinking_models import default_thinking_for

        explicit = str(getattr(self, f"{role}_thinking", "") or "").strip().lower()
        if explicit:
            return explicit
        channel = (provider or "").strip().lower()
        if not channel:
            if role == "writer":
                channel = str(self.writer_provider or self.llm_provider or "").strip().lower()
            else:
                channel = str(getattr(self, f"{role}_provider", "") or "").strip().lower()
        legacy = str(self.minimax_reasoning_effort or "").strip().lower()
        if channel == "minimax" and legacy:
            return legacy
        # 渠道默认：OpenCode Go 默认 off（实测开思考会拖慢并截断正文），
        # 其余渠道保持 high。作者可在角色设置 / 对话框中显式切换。
        return default_thinking_for(channel)

    def get_provider_config(self, role: str) -> dict[str, object]:
        """按 role 读取 writer / assistant / distiller 的独立配置块。

        - role="writer"     : 字段名 = writer_* / 6 字段；与 legacy llm_provider 共存但
                              **不冲突**。委托方（registry._build）若发现 writer_provider
                              为空，会自动委托给原 get_llm_provider() 单例，不复制构建逻辑。
        - role="assistant"  : 字段名 = assistant_* / 6 字段；从不读 legacy llm_provider。
        - role="distiller"  : 字段名 = distiller_* / 6 字段；与 assistant 同构（同样走
                              渠道 legacy 回退），但默认 timeout 更大（长任务）。

        assistant / distiller 共用「渠道回退」逻辑：显式留空时按 provider 渠道名
        去 `_LEGACY_CHANNEL_FIELDS` 借对应的 `*_api_key` / `*_base_url`。
        渠道 "openai" 也在这张表里——通用 OpenAI 兼容接口的端点默认来自
        `openai_base_url`，用户可覆盖。

        返回 dict 字段稳定：provider / api_key / base_url / model / max_tokens /
        timeout / thinking / budget_floor，这是 ProviderRegistry 与
        build_*_provider() 的唯一契约。

        抛出 ValueError 当 role 不是已知值（让上层立刻 fail-fast）。
        """
        if role == "writer":
            return {
                "provider": self.writer_provider,
                "api_key": self.writer_api_key,
                "base_url": self.writer_base_url,
                "model": self.writer_model,
                "max_tokens": self.writer_max_tokens,
                "timeout": self.writer_timeout,
                # 思考档位：显式角色值 > MINIMAX_REASONING_EFFORT（仅 minimax）> high
                "thinking": self.effective_thinking("writer", self.writer_provider),
                # 预算地板开关：on = 不足 FLOOR_FULL 自动抬高；off = 严格按用户值
                "budget_floor": bool(self.writer_budget_floor),
                # 标记：writer 空 provider 时由工厂委托给原 Writer 单例
                "_fallback_to_legacy": not bool(self.writer_provider),
            }
        if role in _CHANNEL_FALLBACK_ROLES:
            # assistant / distiller 同构：按 role 前缀取各自的 6 个字段，
            # 不复制两份代码（避免以后加第 4 个角色时又漏一处）。
            provider = str(getattr(self, f"{role}_provider") or "").strip()
            api_key = str(getattr(self, f"{role}_api_key") or "").strip()
            base_url = str(getattr(self, f"{role}_base_url") or "").strip()
            # providers.yaml 承诺的回退：显式留空 → 按渠道名去 legacy 字段取。
            # 修复前 assistant_api_key 恒为空（yaml 里 assistant.api_key 就是 ""），
            # 于是 build_assistant_provider() 恒定降级 LocalFallback——Assistant 从来
            # 没调过真实模型。注释一直是对的，是代码没跟上。
            # 显式配置优先：非空时**不**被 legacy 值覆盖。
            if not api_key:
                api_key = self._legacy_channel_field(provider, "api_key")
            if not base_url:
                base_url = self._legacy_channel_field(provider, "base_url")
            return {
                "provider": provider,
                "api_key": api_key,
                "base_url": base_url,
                "model": str(getattr(self, f"{role}_model") or "").strip(),
                "max_tokens": getattr(self, f"{role}_max_tokens"),
                "timeout": getattr(self, f"{role}_timeout"),
                "thinking": self.effective_thinking(role, provider),
                "budget_floor": bool(getattr(self, f"{role}_budget_floor")),
                "_fallback_to_legacy": False,
            }
        raise ValueError(f"未知 role: {role!r}（应为 'writer' / 'assistant' / 'distiller'）")


settings = Settings()
