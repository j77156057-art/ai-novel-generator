import { shallowRef } from "vue";
import type { EnsembleChoice, EnsembleOffer } from "@/api/types";

// 许可只存在于当前发起的写作中。聊天文字、恢复任务、设置项都无法代替点击。
type Prompt = {
  offer: Omit<EnsembleOffer, "token">;
  finish: (choice: EnsembleChoice) => void;
};
export const ensemblePrompt = shallowRef<Prompt | null>(null);

export function consentForCurrentPage() {
  const page = window.location.href;
  return (offer: EnsembleOffer, signal?: AbortSignal): Promise<EnsembleChoice> => {
    const ms = new Date(offer.expires_at).getTime() - Date.now();
    if (ensemblePrompt.value || page !== window.location.href || signal?.aborted || !Number.isFinite(ms) || ms <= 0) {
      return Promise.resolve("cancel");
    }
    const { token: _token, ...display } = offer;
    return new Promise(resolve => {
      const cancel = () => finish("cancel");
      const timer = window.setTimeout(cancel, Math.min(600_000, ms));
      function finish(choice: EnsembleChoice) {
        if (ensemblePrompt.value?.finish !== finish) return;
        ensemblePrompt.value = null;
        window.clearTimeout(timer);
        signal?.removeEventListener("abort", cancel);
        resolve(page === window.location.href && !signal?.aborted ? choice : "cancel");
      }
      ensemblePrompt.value = { offer: display, finish };
      signal?.addEventListener("abort", cancel, { once: true });
    });
  };
}
