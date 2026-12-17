import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import EditImpact from "@/components/EditImpact.vue";
import { api } from "@/api/client";
import type { GenerationImpactPreview } from "@/api/types";

vi.mock("@/api/client", () => ({ api: { previewGenerationImpact: vi.fn() } }));
const preview = vi.mocked(api.previewGenerationImpact);
const props = { projectId: 1, generationId: 4, version: "v1", text: "新稿" };
const data: GenerationImpactPreview = {
  generation_id: 4, segment_no: 4, current_text_version: "v1", proposed_text_version: "v2",
  changed: true, coverage: "indexed", affected_count: 1, affected_segments: [7],
  chains: [{
    owner: "余舟", kind: "promise", match: "changed",
    source: { ref: "a", chapter: 4, generation_id: 4, segment: 4, start: 0, state: "pending", quote: "余舟答应送回收据。" },
    affected: [{ ref: "b", chapter: 7, generation_id: 7, segment: 7, start: 0, state: "fulfilled", quote: "余舟归还了收据。" }],
  }],
  foreshadows: [{ id: 1, title: "褪色的落款", status: "open", chapter: 9, segment: null }],
};
beforeEach(() => { vi.useFakeTimers(); preview.mockReset(); });
afterEach(() => vi.useRealTimers());

it("previews only the latest draft and clears stale results immediately", async () => {
  preview.mockResolvedValue(data);
  const view = mount(EditImpact, { props });
  await view.setProps({ text: "又一稿" });
  await vi.advanceTimersByTimeAsync(650);
  expect(preview).toHaveBeenCalledTimes(1);
  expect(preview).toHaveBeenCalledWith(1, 4, "又一稿", "v1", expect.anything());
  expect(view.text()).toContain("第7章 · 已履约");
  expect(view.text()).toContain("计划在第9章回收");
  await view.setProps({ text: "最新稿" });
  expect(view.text()).not.toContain("余舟");
  view.unmount();
  await vi.advanceTimersByTimeAsync(700);
  expect(preview).toHaveBeenCalledTimes(1);
});

it("ignores late responses from other chapters even if abort is ignored", async () => {
  let resolve!: (p: GenerationImpactPreview) => void;
  preview.mockReturnValueOnce(new Promise(r => { resolve = r; }))
    .mockResolvedValueOnce({ ...data, changed: false, chains: [], foreshadows: [] });
  const view = mount(EditImpact, { props });
  await vi.advanceTimersByTimeAsync(650);
  await view.setProps({ projectId: 2, generationId: 5 });
  await vi.advanceTimersByTimeAsync(650);
  resolve(data);
  await nextTick();
  await nextTick();
  expect(view.text()).toContain("正文没有变化");
  expect(view.text()).not.toContain("余舟");
  view.unmount();
});
