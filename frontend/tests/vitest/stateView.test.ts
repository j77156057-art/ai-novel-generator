import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import StateView from "@/components/StateView.vue";

describe("StateView（UB3 / UB4）", () => {
  it("loading 态带 aria-busy 与骨架", () => {
    const wrapper = mount(StateView, { props: { state: "loading" } });
    expect(wrapper.attributes("aria-busy")).toBe("true");
    expect(wrapper.find(".state-skeleton").exists()).toBe(true);
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  });

  it("empty 态显示标题与说明，且不是 alert", () => {
    const wrapper = mount(StateView, {
      props: { state: "empty", title: "还没有存档", detail: "开一局就会有" },
    });
    expect(wrapper.text()).toContain("还没有存档");
    expect(wrapper.text()).toContain("开一局就会有");
    expect(wrapper.attributes("role")).toBe("status");
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
  });

  it("error 态是 alert，并可重试", async () => {
    const wrapper = mount(StateView, {
      props: { state: "error", title: "加载失败", retryable: true },
    });
    expect(wrapper.attributes("role")).toBe("alert");
    const retry = wrapper.find('[data-testid="state-retry"]');
    expect(retry.exists()).toBe(true);
    await retry.trigger("click");
    expect(wrapper.emitted("retry")).toHaveLength(1);
  });

  it("不可重试时没有重试按钮", () => {
    const wrapper = mount(StateView, { props: { state: "error" } });
    expect(wrapper.find('[data-testid="state-retry"]').exists()).toBe(false);
  });

  it("三态切换随 props 变化", async () => {
    const wrapper = mount(StateView, { props: { state: "loading" } });
    expect(wrapper.find(".state-loading").exists()).toBe(true);
    await wrapper.setProps({ state: "empty" });
    expect(wrapper.find(".state-empty").exists()).toBe(true);
    await wrapper.setProps({ state: "error" });
    expect(wrapper.find(".state-error").exists()).toBe(true);
  });
});
