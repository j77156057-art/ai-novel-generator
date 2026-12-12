import { ref } from "vue";

/**
 * 助手页宽屏侧栏的收起状态。
 *
 * 独立成 composable 而不是散在页面里：左/右两栏是彼此独立的开关，
 * 用纯函数固定「只切自己、不影响另一栏」的契约，组件测试不需要挂整页。
 */
export function useSidebarCollapse() {
  /** 左侧会话栏是否收起（宽屏）。 */
  const sessionsCollapsed = ref(false);
  /** 右侧上下文 / 子 Agent 栏是否收起（宽屏）。 */
  const ctxCollapsed = ref(false);

  function toggleSessions(): void {
    sessionsCollapsed.value = !sessionsCollapsed.value;
  }

  function toggleContext(): void {
    ctxCollapsed.value = !ctxCollapsed.value;
  }

  return {
    sessionsCollapsed,
    ctxCollapsed,
    toggleSessions,
    toggleContext,
  };
}
