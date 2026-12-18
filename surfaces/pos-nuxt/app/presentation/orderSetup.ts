/**
 * O ASSISTENTE DA ENCOMENDA: etapas, ordem e prontidão.
 *
 * A regra de "o que falta" NÃO mora aqui. Ela tem dono: `orderSetupIssue`
 * (`usePosSale`), espelho de `validate_sales_mode` no servidor
 * (`shop/services/pos_sales_mode.py`). O issue é a PRIMEIRA pendência na ordem
 * cliente → data → recebimento → endereço; este módulo só traduz essa resposta
 * em etapas. Uma etapa está pronta quando o issue já passou dela. Nada aqui lê o
 * carrinho: se a regra mudar, o assistente acompanha sem ninguém lembrar dele.
 *
 * "Para quando" vem em SEGUNDO, logo depois do cliente (decisão do dono,
 * 19/11/2026, #2754): é a data que diz o que a casa pode prometer, e ela vale
 * antes de se combinar como o pedido será recebido.
 *
 * Por isso as invalidações chegam sozinhas. Tirar o cliente devolve o issue a
 * "customer"; apagar o dia devolve "schedule"; trocar retirada por entrega sem
 * endereço, ou tirar o endereço da entrega, devolve "address". O assistente só
 * precisa obedecer.
 */

export type OrderSetupIssue = "customer" | "schedule" | "fulfillment" | "address" | "";
export type OrderSetupStepKey = Exclude<OrderSetupIssue, "">;

/** A ordem da regra: a mesma em que `orderSetupIssue` pergunta. */
export const ORDER_SETUP_ORDER: readonly OrderSetupStepKey[] = ["customer", "schedule", "fulfillment", "address"];

export const ORDER_SETUP_STEP_LABELS: Record<OrderSetupStepKey, string> = {
  customer: "Cliente",
  fulfillment: "Recebimento",
  address: "Endereço",
  schedule: "Data e horário",
};

export interface OrderSetupStep {
  key: OrderSetupStepKey;
  label: string;
  ready: boolean;
}

/**
 * As etapas da vez. O endereço só existe na entrega, e é a última: na retirada
 * ele não é etapa pulada, é etapa que não existe ("Etapa 3 de 3", não "de 4").
 */
export function orderSetupSteps(issue: OrderSetupIssue, delivery: boolean): OrderSetupStep[] {
  const issueIndex = issue ? ORDER_SETUP_ORDER.indexOf(issue) : ORDER_SETUP_ORDER.length;
  return ORDER_SETUP_ORDER
    .filter((key) => key !== "address" || delivery || issue === "address")
    .map((key) => ({ key, label: ORDER_SETUP_STEP_LABELS[key], ready: ORDER_SETUP_ORDER.indexOf(key) < issueIndex }));
}

/** Uma etapa só abre com todas as anteriores prontas (o molde do `CampaignForm`). */
export function orderSetupStepEnabled(steps: OrderSetupStep[], index: number): boolean {
  return index >= 0 && index < steps.length && steps.slice(0, index).every((step) => step.ready);
}

/** A etapa da vez: a primeira pendente, ou a última quando tudo está pronto. */
export function firstPendingStep(steps: OrderSetupStep[]): OrderSetupStepKey {
  return (steps.find((step) => !step.ready) ?? steps[steps.length - 1])!.key;
}

/**
 * A etapa que NÃO anda sozinha quando fica pronta. A data fica pronta com o dia,
 * mas a etapa ainda pergunta o horário: se o assistente seguisse no toque do
 * dia, o operador nunca chegaria a escolher a hora. Quem segue é ele, no
 * Continuar, depois de marcar o horário ou de deixá-lo a combinar.
 *
 * O cliente também (#2578): a busca mora no cartão, e o cadastro escolhido fica à
 * vista (o selo, os alertas, a restrição alimentar) até o operador conferir e
 * concluir, como no diálogo Cliente (#2825).
 */
const STAYS_WHEN_READY: ReadonlySet<OrderSetupStepKey> = new Set(["customer", "schedule"]);

/**
 * Para onde o assistente vai quando a resposta da regra muda.
 *
 * - A etapa aberta ficou pronta (o operador escolheu no diálogo): segue para a
 *   próxima pendente. É o "assistente": ninguém precisa apertar Continuar
 *   depois de cada diálogo. A exceção é o cliente e a data (`STAYS_WHEN_READY`).
 * - A etapa aberta deixou de existir (entrega virou retirada) ou ficou fechada
 *   porque uma anterior voltou a pendente (o cliente saiu): volta à pendente.
 * - O operador estava no recebimento, já respondido com retirada, e trocou para
 *   entrega: a etapa do endereço acabou de nascer (`addressIsNew`) e a resposta
 *   dele pede o endereço. Sem isto ele ficaria parado numa etapa "pronta" com a
 *   entrega sem endereço logo adiante.
 * - Fora isso, fica onde o operador está (ele pode estar revendo uma etapa feita).
 */
export function nextOrderSetupStep(input: {
  steps: OrderSetupStep[];
  current: OrderSetupStepKey;
  wasReady: boolean;
  /** A etapa do endereço não existia na leitura anterior (retirada virou entrega). */
  addressIsNew?: boolean;
}): OrderSetupStepKey {
  const index = input.steps.findIndex((step) => step.key === input.current);
  if (index < 0 || !orderSetupStepEnabled(input.steps, index)) return firstPendingStep(input.steps);
  if (!input.wasReady && input.steps[index]!.ready && !STAYS_WHEN_READY.has(input.current)) {
    return firstPendingStep(input.steps);
  }
  if (input.addressIsNew && input.current === "fulfillment" && input.steps[index]!.ready) return "address";
  return input.current;
}

/**
 * "NOVA ENCOMENDA" (seção Encomendas): a porta que leva à venda já no modo
 * Encomendas. É um sinal de UMA vez na URL da venda, irmão de `?edit=` e
 * `?redo=`: a tela de venda o lê ao montar, abre a próxima comanda livre no
 * modo Encomendas (`openNewOrder`) e limpa a URL, para recarregar a página não
 * abrir outra.
 */
export const NEW_ORDER_ROUTE = { path: "/", query: { new: "order" } } as const;

export function wantsNewOrder(query: Record<string, unknown>): boolean {
  return String(query.new ?? "").trim() === NEW_ORDER_ROUTE.query.new;
}
