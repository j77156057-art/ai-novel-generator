import { describe, expect, it } from "vitest";
import { useSidebarCollapse } from "@/utils/sidebarCollapse";

describe("useSidebarCollapse · 助手页宽屏侧栏", () => {
  it("默认两栏展开", () => {
    const { sessionsCollapsed, ctxCollapsed } = useSidebarCollapse();
    expect(sessionsCollapsed.value).toBe(false);
    expect(ctxCollapsed.value).toBe(false);
  });

  it("左栏开关只切左栏，不影响右栏", () => {
    const {
      sessionsCollapsed,
      ctxCollapsed,
      toggleSessions,
    } = useSidebarCollapse();

    toggleSessions();
    expect(sessionsCollapsed.value).toBe(true);
    expect(ctxCollapsed.value).toBe(false);

    toggleSessions();
    expect(sessionsCollapsed.value).toBe(false);
  });

  it("右栏开关只切右栏，不影响左栏", () => {
    const {
      sessionsCollapsed,
      ctxCollapsed,
      toggleContext,
    } = useSidebarCollapse();

    toggleContext();
    expect(ctxCollapsed.value).toBe(true);
    expect(sessionsCollapsed.value).toBe(false);

    toggleContext();
    expect(ctxCollapsed.value).toBe(false);
  });
});
