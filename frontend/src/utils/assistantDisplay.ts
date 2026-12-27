import type { AssistantPendingAction, AssistantSeverity } from "@/api/types";

/**
 * 助手界面的展示映射（纯函数，页面与子组件共用，避免两处实现漂移）。
 * 全部走「文字 + 标签样式」双编码：不靠颜色单打独斗。
 */

/**
 * 批次二（2026-12-08）已放权的写操作 → 人话标签。
 *
 * 与后端 `pending_actions.PENDING_ACTION_KINDS` 的新增部分一一对应；
 * 这里同时被「kind 标签」与「风险说明」两处使用，避免两份清单漂移。
 */
const OPERATION_KIND_LABELS: Record<string, string> = {
  snapshot_rollback: "快照回滚",
  snapshot_rollback_group: "整组回滚",
  version_restore: "版本恢复",
  proposal_apply: "应用提案",
  proposal_apply_selected: "批量应用提案",
  distill_start: "启动文风提炼",
  distill_resume: "从断点继续提炼",
  lens_distill_start: "启动镜头蒸馏",
  rule_induction_start: "归纳写作规则",
  persona_save: "保存角色个性",
  voice_cards_build: "构建人物声纹卡",
  style_narrative_repair: "修复文风档案",
  distill_apply: "应用文风档案",
  kg_rebuild: "重建图谱",
  kg_worker_requeue: "批抽重排",
  kg_worker_recover: "批抽恢复",
  kg_worker_backfill: "批抽补建",
  kg_exemption_delete: "撤销图谱豁免",
  bible_character_remove: "删除角色",
  corpus_clean: "清洗语料",
  genre_pack_research: "研究流派",
  chapter_outline_put: "编辑章纲",
  chapter_outline_remove: "清空章纲",
  material_add: "新增素材",
  material_update: "修改素材",
  material_delete: "删除素材",
  story_card_add: "新增设定卡",
  story_card_update: "修改设定卡",
  story_card_delete: "删除设定卡",
  power_system_save: "保存力量体系",
  power_system_clear: "清空力量体系",
  dungeons_save: "保存副本结构",
  dungeons_clear: "清空副本结构",
  character_template_apply: "应用人物模板",
  character_template_clear: "取消应用人物模板",
  character_card_save: "保存角色卡",
  book_digest_start: "生成全书摘要",
  genre_pack_save: "保存流派方法包",
  genre_pack_toggle: "调整方法包状态",
  genre_pack_delete: "删除流派方法包",
};

const BATCH2_KINDS = new Set(Object.keys(OPERATION_KIND_LABELS));

/** severity 同时给文字标签 + 标签 class，双编码。 */
export function severityMeta(s: string): { label: string; tag: string } {
  const map: Record<AssistantSeverity, { label: string; tag: string }> = {
    error: { label: "错误", tag: "err" },
    warn: { label: "警告", tag: "warn" },
    info: { label: "提示", tag: "info" },
  };
  return map[s as AssistantSeverity] ?? { label: "级别未知", tag: "" };
}

/**
 * 待确认卡片的危险等级。
 *
 * 为什么单独一套而不用 severity：severity 说的是「问题有多严重」，
 * 这里说的是「按下确认会发生什么」—— 用户在决定要不要点那个按钮，
 * 判据是后果，不是问题的严重程度。
 *
 * 两档（都带文字，不靠颜色单独承载信息）：
 *   - 高（err）：会**顶掉**已有内容 —— regenerate_segment 重写某段
 *   - 中（warn）：确认本身不顶掉正文 —— generate_next 只新增一段；
 *     proposal 只创建一条待批提案（真正写入要再过批准 → 应用）
 *
 * 判据优先级：`detail.destructive`（服务端显式标注，权威）→ 退回从
 * `body.action` 推断（覆盖式生成）。之所以两条都留：detail 是给界面看的
 * 标注，body 是实际要发的请求体；万一服务端只填了后者，卡片仍能正确
 * 分出「覆盖」与「新增」，不会因为少一个标注就把危险动作显示成安全。
 */
export function pendingActionRiskMeta(
  action: AssistantPendingAction,
): { label: string; tag: string; hint: string } {
  const detail = action.detail ?? {};
  const body = action.body ?? {};
  // 服务端已标注时以它为准；它只在「覆盖 / 不覆盖」上有权威性，
  // 但前提是别和服务端自己能算出来的矛盾 —— 所以下面仍保留推断作为兜底。
  const destructive = detail.destructive === true || body.action === "regenerate_segment";
  if (destructive) {
    const seg = body.segment_no ?? detail.segment_no;
    const isSegmentRewrite = action.kind === "invoke_generation";
    return {
      label: isSegmentRewrite
        ? `高风险 · 覆盖已有段落${seg != null ? ` 第 ${seg} 段` : ""}`
        : `高风险 · ${pendingActionKindLabel(action.kind)}会改动已有数据`,
      tag: "err",
      hint:
        typeof detail.risk_hint === "string" && detail.risk_hint
          ? detail.risk_hint
          : isSegmentRewrite
            ? "确认后已有正文会被顶掉（旧内容进版本历史，可用版本回滚找回）。"
            : "确认后会真的执行，且可能覆盖现有数据；执行前请再读一遍说明。",
    };
  }
  if (action.kind === "proposal") {
    // 提案卡片：确认只 POST /api/assistant/proposals 建一条 **pending** 提案，
    // 正文一个字都不改；真正生效还要再过「批准 → 应用」，改写类到应用时才覆盖
    // 目标段落。此前落到默认分支说成「追加新段落、Writer 会新写一段入库」，
    // 与实际动作完全不符。
    return {
      label: "待确认的改写",
      tag: "warn",
      hint:
        typeof detail.risk_hint === "string" && detail.risk_hint
          ? detail.risk_hint
          : "确认后只创建一条待批提案，不改任何正文；可在卡片上直接「批准并写入」，或去项目页处理。改写类会覆盖目标段落。",
    };
  }
  if (action.kind === "action_proposal") {
    // 动作提案：确认只创建一条待批动作，业务表一个字不动；真正生效还要在
    // 工序链里「批准 → 执行」。说成「追加新段落」会让人以为点一下就开始写。
    const inner = typeof body.kind === "string" ? body.kind : "";
    if (inner === "replan_timeline") {
      return {
        label: "中风险 · 重规划世界线",
        tag: "warn",
        hint:
          typeof detail.risk_hint === "string" && detail.risk_hint
            ? detail.risk_hint
            : "确认后只创建待批动作提案；批准并执行才会重规划世界线（人工追加的节点保留）。",
      };
    }
    if (inner === "extend_plan") {
      return {
        label: "中风险 · 扩展规划",
        tag: "warn",
        hint:
          typeof detail.risk_hint === "string" && detail.risk_hint
            ? detail.risk_hint
            : "确认后只创建待批动作提案；批准并执行才会追加剧情点（章模式会先补章纲）。",
      };
    }
    return {
      label: "待确认的动作",
      tag: "warn",
      hint:
        typeof detail.risk_hint === "string" && detail.risk_hint
          ? detail.risk_hint
          : "确认后只创建待批动作提案，业务数据还没动；批准并执行后才会生效。",
    };
  }
  if (action.kind === "ingest_attachment") {
    // 附件投放：确认后清洗附件、抽样复核并**新增一本参考语料**。
    // 它不写正文，也不碰已有段落 —— 落到默认分支说成「追加新段落」是错的。
    return {
      label: "中风险 · 新增参考语料",
      tag: "warn",
      hint:
        typeof detail.risk_hint === "string" && detail.risk_hint
          ? detail.risk_hint
          : "确认后清洗附件、抽样复核并新增参考语料；不确定的残留会保留待复查，已有正文不受影响。",
    };
  }
  // 批次二的新写操作（除上面已覆盖的破坏性 kind）：统一按「需确认」呈现，
  // 说明文字优先用服务端下发的 risk_hint / hint，不落到「追加新段落」。
  if (BATCH2_KINDS.has(action.kind)) {
    const hint =
      (typeof detail.risk_hint === "string" && detail.risk_hint)
      || (typeof detail.hint === "string" && detail.hint)
      || (typeof detail.note === "string" && detail.note)
      || "";
    return {
      label: `需确认 · ${pendingActionKindLabel(action.kind)}`,
      tag: "warn",
      hint: hint || "确认后才会执行；执行前不会改动任何内容。",
    };
  }
  return {
    label: "中风险 · 追加新段落",
    tag: "warn",
    hint:
      typeof detail.risk_hint === "string" && detail.risk_hint
        ? detail.risk_hint
        : "确认后会新写一段正文，已有段落不受影响。",
  };
}

/** 卡片类型的人话说法；原始 kind 并列显示，便于对账。 */
export function pendingActionKindLabel(kind: string): string {
  if (kind === "ingest_attachment") return "附件投放";
  if (kind === "proposal") return "提案";
  if (kind === "invoke_generation") return "调动生成";
  if (kind === "action_proposal") return "动作提案";
  // 批次二：已放权的写操作。每个 kind 自己的人话名，不落到「待确认动作」。
  return OPERATION_KIND_LABELS[kind] ?? "待确认动作";
}

/**
 * 引导里「助理改了一次配置」的动作名（后端 wizard_actions 的 action 值）。
 *
 * 界面只说改了什么，不出现 set_tier / project.narrative_tier 这类内部标识。
 */
const WIZARD_ACTION_LABELS: Record<string, string> = {
  set_tier: "改提炼档位",
  set_sampling: "改采样章数",
  trigger_distill: "触发提炼",
  set_length: "改每段字数",
  set_chapters: "改章数",
  set_genre: "改类型",
  set_style: "改风格",
  set_outline: "改大纲开关",
  skip_step: "跳过步骤",
  move_step: "调整步骤顺序",
  insert_question: "插入问题",
  undo: "撤销上一步",
};

export function wizardActionLabel(action: string): string {
  return WIZARD_ACTION_LABELS[action] ?? "改配置";
}

/** 动作作用的对象（后端 target 值）→ 人话。 */
const WIZARD_TARGET_LABELS: Record<string, string> = {
  "project.narrative_tier": "提炼档位",
  "project.narrative_sample_chapters": "采样章数",
  "distill run": "提炼任务",
  distill: "提炼任务",
  "project.generation_length": "每段字数",
  "session.answers.chapters": "章数",
  "project.genre": "类型",
  "project.style": "风格",
  "session.answers.outline": "是否先出大纲",
  "session.overrides.skip": "跳过的步骤",
  "session.overrides.order": "步骤顺序",
  "session.overrides.custom": "自定义步骤",
};

export function wizardTargetLabel(target: string): string {
  return WIZARD_TARGET_LABELS[target] ?? "项目设置";
}

/** 联网检索渠道键（与后端 `web_search.service._PROVIDER_LABELS` 同一组）。 */
const WEB_SOURCE_KEYS = new Set([
  "web",
  "tavily",
  "brave",
  "serper",
  "bocha",
  "exa",
  "searxng",
]);

/** evidence.source 的人话说法；内部来源键不直接展示给作者。 */
export function sourceLabel(source: string): string {
  const s = (source || "").toLowerCase();
  if (s === "generation") return "本次生成正文";
  if (s === "novel" || s.startsWith("novel:")) return "参考语料";
  if (s === "kg") return "知识图谱 / 提醒";
  if (s === "fact") return "事实记录";
  if (s === "run") return "助手运行日志";
  if (s === "generated") return "助手调动生成的正文";
  // 联网来源的 source 是渠道键（tavily / brave / serper / bocha / exa / searxng），
  // 对作者统一说「联网检索」，不把渠道键当来源名摆出来。
  if (WEB_SOURCE_KEYS.has(s)) return "联网检索";
  if (s === "bible" || s === "plot_bible") return "剧情圣经";
  if (s === "diagnostic") return "诊断结论";
  if (s === "rollback") return "版本回滚记录";
  if (s.startsWith("project:")) return "项目设定";
  return "来源未识别";
}

/** 长哈希掐头去尾；空值说「哈希未知」。 */
export function shortHash(hash: string | null | undefined): string {
  if (!hash) return "哈希未知";
  return hash.length > 20 ? `${hash.slice(0, 12)}…${hash.slice(-4)}` : hash;
}

/**
 * 附件投放的复核结论 → 人话。
 *
 * 三档语义完全不同，不能共用一句「已检查」：
 *   - `sample_reviewed`：模型抽样看过，没发现问题（**只是抽样**，不等于全书合格）；
 *   - `review_required`：有残留或模型没跑成，语料已入库但标成待人工确认；
 *   - `blocked`：确定性残留没清干净，**没有入库**。
 */
export function checkStatusLabel(status: string): string {
  if (status === "sample_reviewed") return "抽样复核通过";
  if (status === "review_required") return "待人工复核";
  if (status === "blocked") return "未通过，未入库";
  return "复核状态未知";
}

/**
 * 无据断言的 kind → 人话（与后端 `claim_guard.KIND_LABELS` 同义）。
 *
 * 后端 `claim_guard` 判定「答案里声称做过没做过的事」，五类闭集：
 * - `write_done`：声称已写入正文 —— ReAct 没有任何写路径，一律是假的；
 * - `consistency`：声称与图谱/账本一致，但本次没读过对照数据；
 * - `absence`：声称没有异常，但本次没跑对应审核规则；
 * - `existence`：声称图谱/账本里有记录，但本次没读图谱或账本；
 * - `numeric`：引用了观察与问题里都找不到的数字。
 *
 * 后端已给 `label` 时优先用它（目前只有「重复」会覆盖 kind 级默认文案）；
 * 这里保留前端兜底，是为了旧后端只回 kind 时不至于把 `write_done` 这种
 * 内部枚举名直接摆给用户。
 */
const CLAIM_KIND_LABELS: Record<string, string> = {
  write_done: "声称已写入正文（本次没有任何写权限）",
  consistency: "声称与图谱/账本一致（本次未读取对照数据）",
  absence: "声称没有异常（本次未运行对应审核规则）",
  existence: "声称图谱/账本里有记录（本次未读取图谱或账本）",
  numeric: "引用了观察与问题里都没有的数字",
};

/** 一条无据断言 → 人话标签（优先用后端下发的 label）。 */
export function claimKindLabel(claim: {
  kind: string;
  label?: string | null;
}): string {
  const label = (claim.label || "").trim();
  if (label) return label;
  return CLAIM_KIND_LABELS[claim.kind] ?? "未经核对的断言";
}

/**
 * 重写结果的三类「已保存但没完全照做」提示 → 人话行。
 *
 * 后端 `invoke-generation` 在正文**已落库**之后仍会带回三组提示，每条都自带
 * 现成的 `message`（含具体字数与比例）：
 *   - `scope_mismatch`：指令限定了局部，结果却像整段重写；
 *   - `length_drop`：篇幅跌幅超过 20%（用户明确要求精简时不出现）；
 *   - `warnings`：文风硬指标 / 篇幅 / 截断 / 复读等本段告警。
 * 三者都**只提示**，不拦截、不重试。此前前端一个都没读，用户只看到
 * 「已改写：N 字」，等于把「模型没照做」这件事藏起来了。
 */
export function rewriteFeedbackLines(res: {
  scope_mismatch?: Record<string, unknown> | null;
  length_drop?: Record<string, unknown> | null;
  warnings?: string[] | null;
}): string[] {
  const lines: string[] = [];
  const messageOf = (v: Record<string, unknown> | null | undefined): string => {
    if (!v || typeof v !== "object") return "";
    const msg = v.message;
    return typeof msg === "string" ? msg.trim() : "";
  };
  const scope = messageOf(res.scope_mismatch);
  if (scope) lines.push(scope);
  const drop = messageOf(res.length_drop);
  if (drop) lines.push(drop);
  for (const w of res.warnings ?? []) {
    if (typeof w === "string" && w.trim()) lines.push(w.trim());
  }
  return lines;
}

/**
 * 附件投放成功后的回执文案。
 *
 * 后端 `POST /api/assistant/attachments/ingest` 返回的是 `UploadResult`：
 * `novel_id` / `chapters` / `chunks` / `check_status` / `clean_report`。
 * 这些字段此前在卡片上完全没展示 —— 用户点完确认只看到一句「请求已成功送达，
 * 但没拿到可读摘要」，等于「投放成功了没有、投进去多少、要不要复核」全靠猜。
 */
export function ingestAttachmentResultText(res: Record<string, unknown>): string {
  const parts: string[] = [];
  const novelId = res.novel_id;
  if (typeof novelId === "number") parts.push(`参考语料 #${novelId}`);
  if (typeof res.title === "string" && res.title) parts.push(`《${res.title}》`);
  if (typeof res.chapters === "number") parts.push(`${res.chapters} 章`);
  if (typeof res.chunks === "number") parts.push(`${res.chunks} 个文本块`);

  const report = res.clean_report;
  if (report && typeof report === "object") {
    const r = report as Record<string, unknown>;
    if (typeof r.removed_chars === "number" && r.removed_chars > 0) {
      parts.push(`清洗删除 ${r.removed_chars.toLocaleString()} 字`);
    } else if (r.cleaned === false) {
      parts.push("未检出需要清洗的内容");
    }
  }

  if (typeof res.check_status === "string" && res.check_status) {
    parts.push(checkStatusLabel(res.check_status));
  }
  if (!parts.length) return "";
  return `${parts.join("；")}。`;
}

/**
 * 工具轮降级 / 本轮没有调用工具时的明示文案。
 *
 * 必须直说「本次未启用工具」，并把「不会生成待确认卡」讲清 —— 否则模型
 * 一句「这就给你出确认卡」会被作者当成已经提卡，界面却一张卡也没有。
 * 旧后端没有 tool_fallback_reason 时返回空串，调用方不渲染。
 */
export function toolFallbackNoticeText(reason: string | null | undefined): string {
  const detail = String(reason || "").trim().replace(/[。；;\s]+$/u, "");
  if (!detail) return "";
  return `本次未启用工具：${detail}。涉及改设定、改章纲或写操作的请求本次不会生成待确认卡，请稍后重试。`;
}
