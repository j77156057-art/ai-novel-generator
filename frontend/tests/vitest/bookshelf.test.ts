import { afterEach, it, expect, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { api } from "@/api/client";
import ProjectsView from "@/views/ProjectsView.vue";
import { rememberProject } from "@/utils/lastProject";

vi.mock("vue-router", () => ({ useRouter: () => ({push: vi.fn()}) }));
vi.mock("@/api/client", () => ({ api: { deleteProject: vi.fn().mockResolvedValue({title:"雾都来信"}), listProjects: vi.fn(async () => [
  {id: 1, title: "雾都来信", genre: "悬疑", status: "created", segment_count: 12, created_at: "2026-03-01"},
  {id: 2, title: "春日", style: "平实", status: "completed"},
]) } }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.body.innerHTML = "";
});

async function shelf() {
  const wrapper = mount(ProjectsView, {
    attachTo: document.body,
    global: {stubs: {RouterLink: {props: ["to"], template: '<a :href="to"><slot /></a>'}}},
  });
  await flushPromises();
  return wrapper;
}

it("书架筛选不改写最近打开的作品，布局可切换", async () => {
  rememberProject(2);
  const wrapper = mount(ProjectsView, {global: {stubs: {RouterLink: {template: "<a><slot /></a>"}}}});
  await flushPromises();
  expect(wrapper.findAll(".project-card")[1].text()).toContain("最近打开");
  await wrapper.get("#project-search").setValue("悬疑");
  expect(wrapper.findAll(".project-card")).toHaveLength(1);
  expect(wrapper.text()).not.toContain("最近打开");
  await wrapper.get('[aria-label="列表视图"]').trigger("click");
  expect(wrapper.get(".books").classes()).toContain("compact");
  await wrapper.findAll(".filters button")[2].trigger("click");
  expect(wrapper.text()).toContain("没有匹配的书稿");
  await wrapper.get(".empty button").trigger("click");
  expect(wrapper.findAll(".project-card")).toHaveLength(2);
  wrapper.unmount();
  localStorage.clear();
});

it("最近打开的书稿直达正文和本书助手，删除过的编号不替换为别的书", async () => {
  rememberProject(1);
  const wrapper = await shelf();
  const links = wrapper.findAll(".return-actions a");
  expect(links.map(a => a.attributes("href"))).toEqual(["/projects/1", "/projects/1/assistant"]);
  expect(links[0].text()).toContain("继续写作");
  expect(wrapper.get(".return-book").text()).toContain("已写 12 段");
  wrapper.unmount();
  rememberProject(404);
  const next = await shelf();
  expect(next.find(".return-book").exists()).toBe(false);
  next.unmount();
});

it("保存后按作品恢复封面，不采信无效的本地资源名", async () => {
  localStorage.setItem("bookshelf:cover:1:2026-03-01", "unknown");
  const wrapper = await shelf();
  const [bookA, bookB] = wrapper.findAll(".project-card");
  const previous = bookB.get("img").attributes("src");
  expect(bookA.get("img").attributes("src")).not.toContain("unknown");
  await bookA.get(".manage").trigger("click");
  await wrapper.get('input[value="celestial"]').setValue();
  await wrapper.get(".cover-dialog form").trigger("submit");
  expect(bookA.get("img").attributes("src")).toBe("/bindings/celestial.webp");
  expect(bookB.get("img").attributes("src")).toBe(previous);
  wrapper.unmount();
  const next = await shelf();
  expect(next.get(".book img").attributes("src")).toBe("/bindings/celestial.webp");
  next.unmount();
});

it("本地存储不可写时仍应用封面，明确提示刷新可能失效", async () => {
  const wrapper = await shelf();
  vi.stubGlobal("localStorage", { setItem() { throw new Error("no storage"); } });
  await wrapper.get(".manage").trigger("click");
  await wrapper.get('input[value="mist"]').setValue();
  await wrapper.get(".cover-dialog form").trigger("submit");
  expect(wrapper.get(".book img").attributes("src")).toBe("/bindings/mist.webp");
  expect(wrapper.get("[role=status]").text()).toContain("未能保存封面偏好");
  wrapper.unmount();
});

it("在书稿管理中点击删除仍需单独确认，取消不会调用删除接口", async () => {
  const wrapper = await shelf();
  await wrapper.get(".manage").trigger("click");
  await wrapper.get(".cover-dialog .delete").trigger("click");
  expect(wrapper.get("#delete-title").text()).toContain("雾都来信");
  expect(api.deleteProject).not.toHaveBeenCalled();
  await wrapper.get('[aria-labelledby="delete-title"] .ghost').trigger("click");
  expect(api.deleteProject).not.toHaveBeenCalled();
  await wrapper.get(".cover-dialog .delete").trigger("click");
  vi.mocked(api.listProjects).mockResolvedValueOnce([]);
  await wrapper.get('[aria-labelledby="delete-title"] .danger').trigger("click");
  await flushPromises();
  expect(api.deleteProject).toHaveBeenCalledExactlyOnceWith(1);
  expect(wrapper.get(".first-book").text()).toContain("新建第一部书稿");
  wrapper.unmount();
});
