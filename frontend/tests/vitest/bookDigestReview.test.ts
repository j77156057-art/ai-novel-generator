import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, enableAutoUnmount } from "@vue/test-utils";
import BookDigestView from "@/views/BookDigestView.vue";
import { api } from "@/api/client";
import type { BookDigest, BookDigestRelationshipCandidate } from "@/api/types";

vi.mock("vue-router", () => ({ useRoute: () => ({ params: { id: "7" } }) }));
vi.mock("@/api/client", () => ({
  ApiError: class extends Error { status = 500; },
  api: {
    getProject: vi.fn(),
    listNovels: vi.fn(),
    getBookDigest: vi.fn(),
    verifyBookDigest: vi.fn(),
    listDistillJobs: vi.fn(),
    listBookDigests: vi.fn(),
    reviewBookDigestCandidate: vi.fn(),
  },
}));

enableAutoUnmount(afterEach);

const candidate: BookDigestRelationshipCandidate = {
  candidate_id: "candidate-01",
  status: "candidate",
  evidence_verified: true,
  cause: "旧信埋下误会",
  consequence: "两人多年后重逢",
  cause_evidence: { chapter_no: 2, quote: "她把旧信压在抽屉底下" },
  consequence_evidence: { chapter_no: 18, quote: "他终于在车站认出了她" },
};

const baseDigest = {
  id: 3,
  novel_id: 12,
  digest_version: 2,
  mode: "whole",
  mode_reason: null,
  status: "active",
  stats: {},
  verify_passed: true,
  checks: {},
  created_at: null,
  updated_at: null,
  payload: { causal_candidates: [candidate] },
  text: "全书摘要",
} as BookDigest;

it("展示带双端引文的关系候选，并把作者裁决送到后端", async () => {
  let decision: "accepted" | "rejected" | undefined;
  vi.mocked(api.getProject).mockResolvedValue({
    id: 7,
    reference_novel_ids: [12],
  } as never);
  vi.mocked(api.listNovels).mockResolvedValue([{ id: 12, title: "旧车站" }] as never);
  vi.mocked(api.getBookDigest).mockImplementation(async () => ({
    ...baseDigest,
    payload: {
      ...baseDigest.payload,
      relationship_reviews: decision
        ? { [candidate.candidate_id]: { decision } }
        : {},
    },
  }));
  vi.mocked(api.verifyBookDigest).mockResolvedValue({
    novel_id: 12, digest_id: 3, passed: true, checks: {}, stats: {},
  });
  vi.mocked(api.listDistillJobs).mockResolvedValue({ items: [] } as never);
  vi.mocked(api.listBookDigests).mockResolvedValue({ items: [] });
  vi.mocked(api.reviewBookDigestCandidate).mockImplementation(async (_novelId, _candidateId, next) => {
    decision = next;
    return { novel_id: 12, digest_id: 3, candidate_id: candidate.candidate_id, decision: next, updated_at: "now" };
  });

  const page = mount(BookDigestView, {
    global: { stubs: { ProjectNav: true, RouterLink: { template: "<a><slot /></a>" } } },
  });
  await flushPromises();

  expect(page.get(".review-card").text()).toContain("旧信埋下误会 → 两人多年后重逢");
  expect(page.get(".review-evidence").text()).toContain("第 2 章");
  expect(page.get(".review-evidence").text()).toContain("第 18 章");
  const accept = page.findAll("button").find((button) => button.text().includes("确认并用于续写"));
  expect(accept).toBeTruthy();
  await accept!.trigger("click");
  await flushPromises();

  expect(api.reviewBookDigestCandidate).toHaveBeenCalledWith(12, candidate.candidate_id, "accepted");
  expect(page.get(".review-card").text()).toContain("已确认");
  expect(page.text()).toContain("会在可见章节边界内进入续写上下文");

  await page.findAll("button").find((button) => button.text() === "驳回")!.trigger("click");
  await flushPromises();
  expect(api.reviewBookDigestCandidate).toHaveBeenLastCalledWith(12, candidate.candidate_id, "rejected");
  expect(page.get(".review-card").text()).toContain("已驳回");
});
