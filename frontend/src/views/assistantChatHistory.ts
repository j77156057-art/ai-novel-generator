/**
 * 助手本机对话历史的类型与纯函数。
 *
 * 从 `AssistantWorkspace.vue` 抽出：这些逻辑只跟 localStorage 形态、
 * 会话标题/预览格式有关，不持有组件状态。留在 SFC 里的只有「什么时候存、
 * 什么时候恢复、切换会话」这类需要 turns/wizard 状态的编排。
 */
import type {
  AssistantEvidence,
  AssistantPendingAction,
  AssistantThinking,
  AssistantWebSearchMeta,
  AssistantWebSource,
  ExecPhase,
  ExecStep,
} from "@/api/types";

/**
 * 本机对话历史保留多少轮（一问一答算一轮）。
 *
 * 用户口径（2026-12-07）：「不做截断，全部放宽，直接完整输出」——
 * 历史里也要能回看到完整回答，不能只留最近 30 轮。
 * 取 500 轮（1000 条消息）作为上限：足够覆盖长期使用，又不至于把
 * localStorage 撑爆（单条回答通常几 KB）。
 */
export const HISTORY_ROUNDS = 500;
export const HISTORY_MAX_TURNS = HISTORY_ROUNDS * 2;
/** 每个项目最多保留多少个本机会话（超出丢最旧的）。 */
export const MAX_SESSIONS = 100;

export interface StoredTurn {
  role: "user" | "assistant";
  /** 用户原话。 */
  text: string;
  /** 助手回答（引导/通知类消息的正文也落到这里）。 */
  answer: string;
  error: string | null;
  /** 刷新/关页时这条回答仍在流式：恢复后提示内容不完整，可重发上一条。 */
  interrupted?: boolean;
  confidence: number;
  agentRunId: number;
  attachments?: { filename: string }[];
  /** 系统追加的过程消息（生成后追问）：恢复后仍让计划卡跳过它。 */
  synthetic?: boolean;
  evidence?: AssistantEvidence[];
  /** 本轮读取步骤：刷新后仍能看到「读了什么」，不再只剩证据反推。 */
  steps?: { name: string; meta?: string; detail?: string }[];
  /** 推理留痕（字数 / 耗时），刷新后保留「思考了 N 秒」。 */
  thinking?: AssistantThinking | null;
  /** 本轮真实执行快照（阶段 / 投机步骤 / 服务端耗时）；旧存档可缺席。 */
  exec?: StoredExecSnapshot;
  /** 联网检索元信息（含清洗掉的低质条数），刷新后仍能解释来源数量。 */
  webSearch?: AssistantWebSearchMeta | null;
  /** 联网来源：刷新后「联网来源」小窗口仍能看到，不再只剩一句带 [1] 的回答。 */
  webSources?: AssistantWebSource[];
  /**
   * 写作卡片（只存已完成/失败的生成卡）。
   *
   * 不存 pending / running：刷新后那些动作已经不在跑，恢复成可点按钮
   * 只会制造一个必然失败或重复生成的假按钮。卡片只保留「点开看正文」
   * 这一件事，正文本身仍在 generations 表里。
   */
  cards?: StoredCard[];
  chapter?: { generationId: number; segmentNo: number; chapterRange: string | null; chars: number };
}

/** localStorage 里的执行快照：只放展示所需事实，不是可续跑的流。 */
export interface StoredExecSnapshot {
  phase: ExecPhase;
  durationMs?: number | null;
  thinking?: { chars: number; elapsed_ms: number } | null;
  message?: string | null;
  pendingCount?: number | null;
  steps?: ExecStep[];
  /** 保存时仍在流式：恢复后只读，不把旧阶段伪装成正在执行。 */
  interrupted?: boolean;
}

/** 刷新后仍保留的写作卡片（无执行轨迹、无实时进度）。 */
export interface StoredCard {
  action: AssistantPendingAction;
  state: "confirmed" | "failed";
  notice: string;
  segmentNo?: number | null;
  generationId?: number | null;
  textVersion?: string | null;
  feedbackIndex?: number;
  preview?: string;
}

/** 一条本机会话：标题 + 时间 + 已落盘的问答轮次。 */
export interface ChatSession {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  turns: StoredTurn[];
  /** 本会话最后停留的滚动位置（像素）；恢复会话时回到这里而不是强行滚底。 */
  scrollTop?: number;
}

export function historyKeyFor(projectId: number | string): string {
  return `assistant:chat:v1:${projectId}`;
}

export function sessionsKeyFor(projectId: number | string): string {
  return `assistant:sessions:v1:${projectId}`;
}

export function activeSessionKeyFor(projectId: number | string): string {
  return `assistant:active-session:v1:${projectId}`;
}

export function newSessionId(): string {
  return `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

/**
 * 删除一条会话后的落点（`sessions` 按界面显示顺序传入）。
 *
 * - 删的不是当前会话：当前会话不变；
 * - 删的是当前会话：落到原位置的下一条，没有下一条就落到最后一条；
 * - 删空了：返回 null，由调用方补一条空会话（界面不进入「没有会话」的中间态）。
 */
export function nextActiveAfterDelete(
  sessions: ChatSession[],
  removedIndex: number,
  removedId: string,
  activeId: string,
): string | null {
  const rest = sessions.filter((s) => s.id !== removedId);
  if (!rest.length) return null;
  if (activeId !== removedId) return activeId;
  return rest[Math.min(removedIndex, rest.length - 1)].id;
}

/** 会话标题取第一句用户原话（不做模型总结，避免标题与内容漂移）。 */
export function sessionTitleFromTurns(list: StoredTurn[]): string {
  const first = list.find((t) => t.role === "user" && t.text.trim());
  if (!first) return "新对话";
  const text = first.text.trim().replace(/\s+/g, " ");
  // 纯英文单词（如随手输入的 "original"）当标题没有信息量，中文界面里也突兀；
  // 退回第一条助手回答的开头，仍没有就用「新对话」。
  if (/^[A-Za-z][A-Za-z0-9_.-]*$/.test(text)) {
    const answer = list.find((t) => t.role === "assistant" && (t.answer || "").trim());
    const head = (answer?.answer ?? "")
      .replace(/[#>*`|_-]/g, "")
      .replace(/\s+/g, " ")
      .trim();
    if (!head) return "新对话";
    return head.length > 18 ? head.slice(0, 18) + "…" : head;
  }
  return text.length > 18 ? text.slice(0, 18) + "…" : text;
}

export function sessionPreview(session: ChatSession): string {
  const last = [...session.turns]
    .reverse()
    .find((t) => t.role === "assistant" && (t.answer || "").trim());
  if (!last) return "还没有消息";
  const text = last.answer
    .replace(/[#>*`|_-]/g, "")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > 36 ? text.slice(0, 36) + "…" : text;
}

export function sessionTimeLabel(session: ChatSession): string {
  const diff = Date.now() - session.updatedAt;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  const d = new Date(session.updatedAt);
  if (d.toDateString() === new Date().toDateString()) {
    return `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

/**
 * 证据落盘：**完整保留**，不再只留前 6 条、每条截 400 字。
 *
 * 用户口径（2026-12-07）：不做截断，全部放宽。回看历史时证据原文也要完整。
 */
export function trimEvidence(list: AssistantEvidence[]): AssistantEvidence[] {
  return list.map((ev) => ({ ...ev }));
}

/** 对账用的文本指纹：同一角色 + 归一化后的正文。 */
function storedKey(turn: StoredTurn): string {
  if (turn.chapter) return `chapter:${turn.chapter.generationId}`;
  const body = turn.role === "user" ? turn.text : turn.answer || turn.text;
  return `${turn.role}\u0000${body.replace(/\s+/g, " ").trim()}`;
}

/**
 * 合并紧邻的重复问答块。
 *
 * 旧恢复逻辑把「本机历史」和「服务端对话记录」各回放一次，重复内容又被
 * `saveHistory` 写回 localStorage，刷新一次就多一份。这里只处理**紧邻且
 * 整块相同**的重复：
 * - 两条以上的重复块必须含助手消息，用户连发同一条短消息不会被误删；
 * - 单条重复只在两条都是助手消息时合并（同一句助手正文连排只可能是回放
 *   重复，正常对话里中间一定隔着用户消息）。
 */
export function collapseRepeatedBlocks(list: StoredTurn[]): StoredTurn[] {
  if (list.length < 2) return list;
  const out: StoredTurn[] = [];
  for (const turn of list) {
    out.push(turn);
    for (let size = Math.floor(out.length / 2); size >= 1; size -= 1) {
      const head = out.length - 2 * size;
      const tailStart = out.length - size;
      let same = true;
      for (let i = 0; i < size; i += 1) {
        if (storedKey(out[head + i]) !== storedKey(out[tailStart + i])) {
          same = false;
          break;
        }
      }
      if (!same) continue;
      const singleAssistant = size === 1 && out[tailStart].role === "assistant";
      const blockWithAssistant =
        size >= 2 && out.slice(tailStart).some((t) => t.role === "assistant");
      if (singleAssistant || blockWithAssistant) {
        out.splice(tailStart, size);
        break;
      }
    }
  }
  return out;
}

export function readStoredSessions(projectId: number | string): ChatSession[] {
  try {
    const raw = localStorage.getItem(sessionsKeyFor(projectId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (s): s is ChatSession =>
          !!s &&
          typeof s === "object" &&
          typeof (s as ChatSession).id === "string" &&
          Array.isArray((s as ChatSession).turns),
      )
      // 旧存档里可能存着纯英文标题（如 "original"）：读出来时按同一套规则重算，
      // 否则改完规则老会话还是旧标题。
      .map((s) => {
        const title = typeof s.title === "string" ? s.title : "";
        if (!/^[A-Za-z][A-Za-z0-9_.-]*$/.test(title.trim())) return s;
        return { ...s, title: sessionTitleFromTurns(s.turns) };
      });
  } catch {
    return [];
  }
}

/** 旧版单会话记录 → 一条会话（迁移后仍读旧键，不做破坏性删除）。 */
export function migrateLegacyHistory(
  projectId: number | string,
): ChatSession | null {
  try {
    const raw = localStorage.getItem(historyKeyFor(projectId));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return null;
    const turns = parsed.filter(
      (t): t is StoredTurn => !!t && typeof t === "object",
    );
    if (!turns.length) return null;
    const now = Date.now();
    return {
      id: newSessionId(),
      title: sessionTitleFromTurns(turns),
      createdAt: now,
      updatedAt: now,
      turns,
    };
  } catch {
    return null;
  }
}
