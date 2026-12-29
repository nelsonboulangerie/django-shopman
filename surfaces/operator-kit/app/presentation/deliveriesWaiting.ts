// O selo de Entregas, a parte pura: a mesma regra no Gestor e no PDV.
import { UNKNOWN_COUNT } from "./countChip";

/**
 * O que o selo de Entregas mostra, a partir da resposta de `deliveries/count/`:
 * o número; `null` ("?") quando o servidor não conseguiu contar ou a leitura falhou;
 * `undefined` (nenhum selo) enquanto a primeira resposta não chegou.
 */
export function deliveriesWaitingBadge(
  response: { waiting?: number | null } | null | undefined,
  failed: boolean,
): number | null | undefined {
  // A última leitura manda: se ela falhou, o número que ficou de antes já não vale.
  if (failed || response?.waiting === null) return null;
  return typeof response?.waiting === "number" ? response.waiting : undefined;
}

/** O texto do selo de uma seção: "?" no desconhecido, nada no zero. */
export function sectionBadge(count: number | null | undefined): string | undefined {
  if (count === null) return UNKNOWN_COUNT;
  return count ? String(count) : undefined;
}
