import { mount, flushPromises } from "@vue/test-utils";
import { beforeEach, expect, it, vi } from "vitest";
import EditReview from "@/components/EditReview.vue";
import { api } from "@/api/client";
import type { GenerationOut, EditReviewResult } from "@/api/types";

vi.mock("@/api/client", () => ({ api: { reviewEdit: vi.fn(), decideRevision: vi.fn() } }));
const targets = [10, 20].map(id => ({ id, chapter: id, segment: id, version: "v" + id, topics: ["余舟 · 承诺"] }));
const props = { projectId: 1, sourceId: 9, version: "v9", targets,
  segments: targets.map(t => ({ id: t.id, text_version: t.version, text: "余舟递出收据。" } as GenerationOut)) };
const candidate = { id: 7, generation_id: 10, status: "pending", text: "余舟递出照片。" } as EditReviewResult;
beforeEach(() => vi.resetAllMocks());

it("reviews linked chapters without applying drafts until the author chooses", async () => {
  vi.mocked(api.reviewEdit).mockResolvedValueOnce({ item: candidate })
    .mockResolvedValueOnce({ item: { ...candidate, status: "clear" } });
  vi.mocked(api.decideRevision).mockResolvedValueOnce({ item: { ...candidate, status: "applied" } });
  const view = mount(EditReview, { props });
  await view.get("button").trigger("click");
  await flushPromises();
  expect(api.reviewEdit).toHaveBeenCalledTimes(2);
  expect(view.text()).toContain("未发现直接矛盾");
  expect(view.get(".removed").text()).toBe("收据");
  expect(view.get(".added").text()).toBe("照片");
  expect(api.decideRevision).not.toHaveBeenCalled();
  await view.get(".primary").trigger("click");
  await flushPromises();
  expect(api.decideRevision).toHaveBeenCalledWith(1, 10, 7, "apply");
  expect(view.emitted("applied")).toEqual([[[]]]);
});

it("does not submit a different draft or keep scheduling after a stop", async () => {
  let end!: (value: { item: EditReviewResult }) => void;
  vi.mocked(api.reviewEdit).mockReturnValueOnce(new Promise(r => { end = r; }));
  const view = mount(EditReview, { props });
  await view.get("button").trigger("click");
  await view.get("button").trigger("click");
  end({ item: candidate });
  await flushPromises();
  expect(api.reviewEdit).toHaveBeenCalledTimes(1);
  await view.setProps({ segments: [] });
  expect(view.find(".primary").exists()).toBe(false);
  expect(view.text()).toContain("后文已变化");
});
