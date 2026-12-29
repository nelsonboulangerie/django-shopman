// Os limites por dia (/recipes/limits, n29-mais-de-99): POST em recipes/limits/<ref>/ decide e DELETE
// desfaz. O item decidido fica no lugar, para dar tempo de desfazer; a ordem se refaz ao abrir a tela de novo.
import type { DailyLimitProjection, DailyLimitsResponse } from "~/types/recipeBook";

/** Por que o número digitado não serve, ou vazio. É a régua do servidor (`parse_limit`): nada se arredonda nem se corta. */
export function limitProblem(typed: string): string {
  const text = typed.trim().replace(",", ".");
  if (/^[0-9]{1,9}([.][0-9]{1,2})?$/.test(text) && Number(text) > 0) return "";
  return "Digite um número maior que zero, sem ponto de milhar. Exemplo: 1200 ou 2,5.";
}

export function useDailyLimits() {
  const { data, pending, error, refresh } = useFetch<DailyLimitsResponse>("/api/v1/backstage/recipes/limits/", {
    key: "daily-limits",
    server: true,
  });

  const items = computed(() => data.value?.limits.items ?? []);
  const forbidden = computed(() => httpError(error.value).status === 403);
  /** Cada item grava por si: a trava e a recusa moram no cartão dele. */
  const busy = ref<Record<string, boolean>>({});
  const failures = ref<Record<string, string>>({});

  async function send(ref: string, options: { method: "POST" | "DELETE"; body: Record<string, unknown> }) {
    if (busy.value[ref]) return null;
    busy.value[ref] = true;
    failures.value[ref] = "";
    try {
      const url = `/api/v1/backstage/recipes/limits/${encodeURIComponent(ref)}/`;
      const { item } = await $fetch<{ item: DailyLimitProjection }>(url, options);
      const next = items.value.map((row) => (row.ref === ref ? item : row));
      data.value = { limits: { items: next, pending_total: next.filter((row) => row.status === "pending").length } };
      return item;
    } catch (err) {
      failures.value[ref] = httpErrorMessage(err, "Não foi possível gravar o limite. Tente de novo.");
      return null;
    } finally {
      busy.value[ref] = false;
    }
  }

  /** `limit` nulo = segue sem limite. `seen` é o número da ficha que a tela tinha: se mudou no meio, o servidor recusa. */
  const decide = (item: DailyLimitProjection, limit: string | null) =>
    send(item.ref, { method: "POST", body: { limit, seen: item.seen } });
  const undo = (item: DailyLimitProjection) => send(item.ref, { method: "DELETE", body: { seen: item.seen } });

  return { items, forbidden, pending, error, refresh, decide, undo, busy, failures };
}
