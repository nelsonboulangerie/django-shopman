/**
 * O "Voltar ao PDV" de quem abriu as Entregas por lá (`?from=pos`, com `&tab=` da comanda
 * que estava aberta). O endereço é o do PDV que o Gestor conhece; da URL entra só a comanda.
 * Vazio = não veio do PDV.
 */
export function posReturnHref(posUrl: string, query: { from?: unknown; tab?: unknown }): string {
  const base = String(posUrl || "").replace(/\/+$/, "");
  if (!base || query.from !== "pos") return "";
  const tab = typeof query.tab === "string" ? query.tab.trim() : "";
  return tab ? `${base}/?tab=${encodeURIComponent(tab)}` : `${base}/`;
}
