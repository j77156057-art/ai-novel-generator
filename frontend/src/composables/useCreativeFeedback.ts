import { computed, ref, type InjectionKey } from "vue";
import { api } from "@/api/client";
import type { CreativeFeedbackOut, GenerationOut } from "@/api/types";
import { errorText } from "@/utils/errors";

export type FeedbackTarget = Pick<CreativeFeedbackOut, "target_key" | "target_kind">
  & Partial<Pick<CreativeFeedbackOut, "agent_run_id" | "segment_no" | "chat_session_id">>;

export function generationTarget(
  segment?: Pick<GenerationOut, "id" | "segment_no" | "text_version">,
  runId?: number,
): FeedbackTarget | undefined {
  if (!segment?.id || !segment.text_version) return;
  return {
    target_key: `generation:${segment.id}:${segment.text_version}`,
    target_kind: "generation",
    segment_no: segment.segment_no,
    agent_run_id: runId || null,
  };
}

export function feedbackLabel(target: FeedbackTarget): string {
  if (target.target_kind === "generation") return `第 ${target.segment_no} 段`;
  return target.target_kind === "plan" ? "这条回复" : "这张方案卡";
}

export function discussionDraft(item: CreativeFeedbackOut): string {
  return [
    "只讨论这条反馈，先别改正文。请给出可选的调整思路，等我确认。",
    `对象是${feedbackLabel(item)}，摘录如下\n${item.target_excerpt}`,
    item.instruction ? `我的意见是${item.instruction}` : "我想换个方向。",
  ].join("\n");
}

export function useCreativeFeedback(
  projectId: number,
  session: () => string,
  discuss: (draft: string) => string,
  chatSession: () => string | null = session,
) {
  const byTarget = ref<Record<string, CreativeFeedbackOut>>({});
  const loading = ref(false);
  const error = ref("");
  const history = computed(() => Object.values(byTarget.value).sort((a, b) =>
    Number(!!b.preference) - Number(!!a.preference)
      || (b.updated_at || "").localeCompare(a.updated_at || "") || b.id - a.id));

  function merge(item: CreativeFeedbackOut) {
    if (item.project_id !== projectId) return;
    // 旧客户端按段号保存的案例仍按服务端回传的正文版本定位。
    const key = item.generation_id && item.text_version
      ? `generation:${item.generation_id}:${item.text_version}` : item.target_key;
    const current = byTarget.value[key];
    if (!current || current.revision < item.revision) {
      byTarget.value[key] = { ...item, target_key: key };
    } else if (current.revision === item.revision && item.decisions) {
      // 采纳或撤销候选不会改动偏好本身的版本号。
      current.decisions = item.decisions;
    }
  }

  async function load() {
    if (loading.value) return;
    loading.value = true;
    error.value = "";
    try {
      let cursor: number | undefined;
      do {
        const page = await api.listCreativeFeedback(projectId, cursor);
        page.items.forEach(merge);
        if (!page.before_id) break;
        if (cursor && page.before_id >= cursor) throw new Error("反馈分页未向前推进");
        cursor = page.before_id;
      } while (cursor);
    } catch (err) {
      error.value = errorText(err);
    } finally {
      loading.value = false;
    }
  }

  async function record(target: FeedbackTarget, revision: number,
    feedback: CreativeFeedbackOut["feedback"], instruction: string) {
    const previous = byTarget.value[target.target_key];
    const response = await api.recordCreativeFeedback({
      project_id: projectId,
      target_key: target.target_key,
      target_kind: target.target_kind,
      agent_run_id: previous?.agent_run_id ?? target.agent_run_id,
      segment_no: target.segment_no,
      chat_session_id: previous?.chat_session_id ?? target.chat_session_id ?? chatSession(),
      expected_revision: revision,
      feedback,
      instruction: instruction.trim(),
    });
    merge(response.feedback);
    return response.feedback;
  }

  async function setPreference(id: number, revision: number, value: string) {
    const response = await api.setCreativePreference(id, {
      project_id: projectId,
      expected_revision: revision,
      preference: value.trim(),
    });
    merge(response.feedback);
  }
  return { byTarget, history, error, loading, load, record, setPreference, session, discuss };
}

export const creativeFeedbackKey: InjectionKey<ReturnType<typeof useCreativeFeedback>> =
  Symbol("creativeFeedback");
