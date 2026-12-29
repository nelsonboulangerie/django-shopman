// Os limites por dia (/recipes/limits, n29-mais-de-99): a sugestão que sai das vendas,
// o que vale hoje e a decisão de quem gere. GET /api/v1/backstage/recipes/limits/;
// POST em recipes/limits/<ref>/ decide e DELETE desfaz. O item decidido fica no lugar,
// para dar tempo de desfazer; a ordem se refaz ao abrir a tela de novo.
import type { DailyLimitDecisionResponse, DailyLimitProjection, DailyLimitsResponse } from "~/types/recipeBook";

export function useDailyLimits() {
  const { data, pending, error, refresh } = useFetch<DailyLimitsResponse>("/api/v1/backstage/recipes/limits/", {
    key: "daily-limits",
    server: true,
  });

  const items = computed(() => data.value?.limits.items ?? []);
  const forbidden = computed(() => httpError(error.value).status === 403);
  const busyRef = ref("");
  /** A recusa mora no cartão do item, junto do botão que a causou. */
  const failure = ref({ ref: "", message: "" });

  async function send(ref: string, options: { method: "POST" | "DELETE"; body?: Record<string, unknown> }): Promise<boolean> {
    if (busyRef.value) return false;
    busyRef.value = ref;
    failure.value = { ref: "", message: "" };
    try {
      const { item } = await $fetch<DailyLimitDecisionResponse>(
        `/api/v1/backstage/recipes/limits/${encodeURIComponent(ref)}/`,
        options,
      );
      if (item && data.value) {
        const next = data.value.limits.items.map((row) => (row.ref === ref ? item : row));
        data.value = {
          limits: { items: next, pending_total: next.filter((row) => row.status === "pending").length },
        };
      }
      return true;
    } catch (err) {
      failure.value = { ref, message: httpErrorMessage(err, "Não foi possível gravar o limite. Tente de novo.") };
      return false;
    } finally {
      busyRef.value = "";
    }
  }

  /** `limit` nulo = segue sem limite. `seen` é o que a tela mostrava: se mudou no meio, o servidor recusa. */
  const decide = (item: DailyLimitProjection, limit: string | null) =>
    send(item.ref, { method: "POST", body: { limit, seen: item.current } });
  const undo = (item: DailyLimitProjection) => send(item.ref, { method: "DELETE" });

  return { items, forbidden, pending, error, refresh, decide, undo, busyRef, failure };
}
