/**
 * O cupom no balcão: o mesmo da loja, com as mesmas regras (o servidor decide).
 *
 * A tela só normaliza o que o operador digitou e lê a recusa que o servidor
 * mandou para o campo do cupom. Quem diz se o cupom vale, e quanto, é a revisão
 * (`coupon` na projeção); a tela não faz conta de desconto.
 */

/** O código como o cadastro o guarda: sem espaços, em maiúsculas. */
export function normalizeCouponCode(raw: string | null | undefined): string {
  return String(raw || "").replace(/\s+/g, "").toUpperCase();
}

/**
 * A recusa do cupom (o que aconteceu e o que fazer), se a falha da revisão é do
 * campo do cupom. Vazio quando a falha é de outra coisa: ela segue o caminho de
 * sempre (o motivo no total e "Tentar de novo").
 */
export function couponRefusalText(data: unknown): string {
  const record = data && typeof data === "object" ? data as Record<string, unknown> : null;
  // O `error` do envelope da casa (`{detail, error: {code, field, message, recovery}}`).
  const refusal = record?.error && typeof record.error === "object" ? record.error as Record<string, unknown> : null;
  const field = typeof refusal?.field === "string" ? refusal.field : typeof record?.field === "string" ? record.field : "";
  if (field !== "coupon_code") return "";
  const message = typeof refusal?.message === "string" && refusal.message
    ? refusal.message
    : typeof record?.detail === "string" ? record.detail : "";
  const recovery = typeof refusal?.recovery === "string" ? refusal.recovery : "";
  return [message, recovery].filter(Boolean).join(" ");
}
