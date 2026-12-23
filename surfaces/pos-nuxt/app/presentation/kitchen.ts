// Presentation — kitchen handoff / fire-to-kitchen (spec §2.5, anti-fraud).
//
// Pure transforms for the progressive fire affordance: which lines are still
// firable vs already `fired`, the unfired count, the fire-button view (label
// from the `fire_tab` Action — never an invented CTA — plus the live delta
// count), and the per-line state that drives the badge + the unfire affordance.
//
// Fire is the named, auditable act (food to the kitchen before payment), so the
// state must be unambiguous: the operator always sees exactly what has gone to
// the kitchen and what is still pending. Firing dispatches the lines that have
// not gone yet (the Core dedups by `line_id`, so nothing duplicates); unfire
// cancels a single still-cancellable line. Zero policy — capability and
// per-line `fired` come from the Projection; this module only shapes them.

import type { POSCartItem } from "~/types/pos";
import type { ActionAffordance } from "~/presentation/actions";
import { isWeighedLine, lineUnits } from "~/presentation/weighed";

/** Linhas enviadas que a cozinha ainda não encerrou: o "na cozinha" do cabeçalho.
 *  A pronta e a cancelada já saíram de lá; contá-las aqui fazia o cabeçalho dizer
 *  "1 na cozinha" com a linha dizendo "Pronto". */
export function inKitchenCount(items: POSCartItem[]): number {
  return items.filter((item) => item.fired && item.kitchen_status !== "done" && item.kitchen_status !== "cancelled").length;
}

/** Linhas que a cozinha deu como prontas. */
export function readyCount(items: POSCartItem[]): number {
  return items.filter((item) => item.fired && item.kitchen_status === "done").length;
}

/**
 * Encaixa o estado da COZINHA lido agora (`kitchen_status`, `kitchen_tickets` do GET
 * da comanda) nas linhas da tela, pela identidade da linha. O resto da linha é do
 * operador (quantidade, observação, desconto ainda não gravados) e não se toca.
 * Devolve a MESMA lista quando nada mudou: a comanda não redesenha à toa.
 */
export function mergeKitchenState<T extends POSCartItem>(items: readonly T[], server: readonly POSCartItem[]): readonly T[] {
  const byLine = new Map(server.map((item) => [item.line_id, item]));
  let changed = false;
  const next = items.map((item) => {
    const read = byLine.get(item.line_id);
    if (!read) return item;
    const status = read.kitchen_status ?? "";
    const tickets = read.kitchen_tickets ?? [];
    if ((item.kitchen_status ?? "") === status && JSON.stringify(item.kitchen_tickets ?? []) === JSON.stringify(tickets)) return item;
    changed = true;
    return { ...item, kitchen_status: status, kitchen_tickets: tickets };
  });
  return changed ? next : items;
}

/**
 * Unidades que a cozinha TEM em mãos — o que ela já está fazendo.
 *
 * `fired_qty` é a quantidade no instante do disparo; a linha pode ter encolhido
 * depois (ver `kitchenSurplusQty`), e quem está no fogão não encolheu junto.
 */
export function firedKitchenQty(items: POSCartItem[]): number {
  return items.reduce(
    (total, item) => total + (isWeighedLine(item) ? (item.fired ? 1 : 0) : (item.fired_qty ?? (item.fired ? item.qty : 0))),
    0,
  );
}

/** "1 item" / "3 itens" — a unidade em que o balcão fala. */
function unidades(qty: number): string {
  return qty === 1 ? "1 item" : `${qty} itens`;
}

/**
 * O que finalizar VAI FAZER com a cozinha, dito ao operador antes do Validar.
 *
 * ⚠️ Conta UNIDADES, e é o ponto todo desta função. A frase contava LINHAS, e
 * dizia "1 item já está na cozinha" quando o que estava lá eram três chás de uma
 * linha só — número errado, na tela onde ele confere o que já saiu. Pior depois
 * da identidade por linha: o mesmo produto agora ocupa duas linhas, e "linha"
 * virou artefato interno, que ninguém fala em voz alta. O botão de enviar já
 * conta unidades; esta frase concorda com ele.
 */
export function kitchenHandoffNote(
  items: POSCartItem[],
  options: {
    deferred?: boolean;
    waitsPayment?: boolean;
    /**
     * A linha AINDA NÃO enviada vai à cozinha ao finalizar? (o roteamento real, ver
     * `kitchenBoundSkus`). Ausente = todas vão. O pão de vitrine na venda de balcão não
     * vai: a frase prometia cozinha e o pedido concluía na hora (beta 05/11, PDV-09).
     */
    goesToKitchen?: (item: POSCartItem) => boolean;
  } = {},
): string {
  if (!items.length) return "";
  const naCozinha = firedKitchenQty(items);
  const bound = options.goesToKitchen;
  const aEnviar = unfiredCount(bound ? items.filter((item) => item.fired || bound(item)) : items);
  if (!naCozinha && !aEnviar) return "";
  if (!naCozinha) {
    // Encomenda para outro dia não vai para a cozinha ao validar: o pedido
    // espera a data combinada (`lifecycle.awaits_kitchen_release`) e só então
    // aparece no KDS. "Ao validar, vai para a cozinha" era promessa falsa.
    if (options.deferred) {
      return `${aEnviar === 1 ? "O item vai" : `Os ${aEnviar} itens vão`} para a cozinha no dia da encomenda.`;
    }
    // Encomenda cobrada por Pix ou link: o pedido espera o dinheiro entrar
    // (`lifecycle._on_accepted` segura o KDS do não pago; `_on_paid` solta).
    if (options.waitsPayment) {
      return `${aEnviar === 1 ? "O item vai" : `Os ${aEnviar} itens vão`} para a cozinha quando o pagamento entrar.`;
    }
    return `Ao validar, ${aEnviar === 1 ? "o item vai" : `os ${aEnviar} itens vão`} para a cozinha.`;
  }
  if (aEnviar) {
    return `${unidades(naCozinha)} já ${naCozinha === 1 ? "está" : "estão"} na cozinha; mais ${aEnviar === 1 ? "1 vai" : `${aEnviar} vão`} ao validar.`;
  }
  return naCozinha === 1 ? "O item já está na cozinha." : `Os ${naCozinha} itens já estão na cozinha.`;
}

/**
 * Para onde vai cada SKU que tem estação, pelo roteamento real (`kitchen_station`).
 * É o que a COMANDA mostra ("vai à cozinha") e o que o Envio Auto/Manual alcança: o
 * "Enviar" da comanda manda tudo que tem estação, preparo ou separação.
 */
export function kitchenRoutedSkus(
  products: ReadonlyArray<{ sku: string; kitchen_station?: string }>,
): Record<string, string> {
  const map: Record<string, string> = {};
  for (const product of products) {
    if (product.kitchen_station) map[product.sku] = product.kitchen_station;
  }
  return map;
}

/**
 * Os SKUs que vão à cozinha AO FINALIZAR, pelo roteamento real (`kitchen_station` e
 * `kitchen_prep` do catálogo, `services/kds.kitchen_routes_for_skus`).
 *
 * Na venda de balcão (o cliente leva agora) só o feito na hora vai: o fechamento
 * despacha com `prep_only` e o pão de vitrine, que está na mão do cliente, não vira
 * ticket de separação. Na encomenda vai tudo que tem estação.
 */
export function kitchenBoundSkus(
  products: ReadonlyArray<{ sku: string; kitchen_station?: string; kitchen_prep?: boolean }>,
  options: { counter: boolean },
): Record<string, string> {
  const routed = kitchenRoutedSkus(products);
  if (!options.counter) return routed;
  const prep = new Set(products.filter((product) => product.kitchen_prep).map((product) => product.sku));
  return Object.fromEntries(Object.entries(routed).filter(([sku]) => prep.has(sku)));
}

export interface FireRefusalView {
  title: string;
  description: string;
  /** A saída de um toque: abrir o Pagamento para cobrar a encomenda. */
  action: { label: string; opens: "payment" };
}

/**
 * A recusa do "Enviar à cozinha" que tem saída própria: a encomenda ainda não
 * foi paga (`preorder_unpaid`, política da casa: encomenda cobra antes). O
 * operador não precisa adivinhar o próximo passo; o aviso o leva ao Pagamento.
 * Outras recusas seguem pelo aviso de erro de sempre (`null`).
 */
export function fireRefusalView(failure: { code?: string; message?: string; recovery?: string } | null | undefined): FireRefusalView | null {
  if (failure?.code !== "preorder_unpaid") return null;
  return {
    title: failure.message || "Esta encomenda ainda não foi paga.",
    description: failure.recovery || "Cobre no Pagamento.",
    action: { label: "Abrir Pagamento", opens: "payment" },
  };
}

/**
 * Unidades ainda a enviar — o que um fire despacharia agora.
 *
 * ⚠️ A conta é de UNIDADES, não de linhas: "Enviar 1" com três croissants
 * pendentes é o número errado, porque o que a cozinha vai fazer são três. Mas a
 * pergunta por LINHA é binária — ela foi ou não foi. Já houve aqui um
 * `pendingKitchenQty` que respondia "quanto dela já foi", e ele só existia
 * porque a linha era uma por SKU: pedir mais um chá aumentava a quantidade de
 * uma linha já disparada. Agora o segundo chá é uma linha nova, e meia-linha
 * deixou de existir.
 */
export function unfiredCount(items: POSCartItem[]): number {
  return items.reduce((total, item) => total + (item.fired ? 0 : lineUnits(item)), 0);
}

/** Nada mais a enviar (e há ao menos uma linha). */
export function allLinesFired(items: POSCartItem[]): boolean {
  return items.length > 0 && items.every((item) => Boolean(item.fired));
}

export type KitchenLineState = "unfired" | "fired" | "fired_cancellable";

/**
 * Per-line kitchen state. A fired line is cancellable only when the channel
 * offers unfire; otherwise it shows as a non-interactive "in the kitchen"
 * marker.
 *
 * Uma linha que a cozinha já ENCERROU (pronta ou cancelada) deixa de ser
 * cancelável: desfazer o envio de algo que já saiu do fogão não é um gesto de
 * tela, é uma conversa com quem está lá dentro.
 */
export function kitchenLineState(item: POSCartItem, options: { canUnfire: boolean }): KitchenLineState {
  if (!item.fired) return "unfired";
  const settled = item.kitchen_status === "done" || item.kitchen_status === "cancelled";
  return options.canUnfire && !settled ? "fired_cancellable" : "fired";
}

/** O que o selo da linha DIZ, e a cor funcional que ele merece.
 *
 * "Na cozinha" era selo fixo: o ticket virava pronto (ou era cancelado) e o
 * balcão continuava anunciando o estado do minuto do disparo. O texto agora seg
 * o ticket, e só duas situações ganham cor — pronto (verde, é dinheiro na mão do
 * cliente) e cancelado (vermelho, exige ação de quem está no caixa). Em
 * andamento é neutro, como o resto do PDV.
 */
export interface KitchenBadgeView {
  label: string;
  tone: "neutral" | "success" | "destructive" | "warning";
}

/**
 * A cozinha está fazendo MAIS do que a conta cobra?
 *
 * ⚠️ O caminho da diferença NEGATIVA: a linha foi para a cozinha com 3 e o
 * operador baixou para 1 (cliente desistiu, digitou errado). Nada é disparado —
 * até aí certo, ninguém quer duplicar —, só que nada é DESFEITO também: o fogão
 * segue com 3 e a conta cobra 1. Dois pães a menos no caixa e ninguém sabe.
 */
export function kitchenSurplusQty(item: POSCartItem): number {
  return Math.max(0, (item.fired_qty ?? 0) - item.qty);
}

export function kitchenBadge(item: POSCartItem): KitchenBadgeView {
  // A COZINHA FAZ MAIS DO QUE A CONTA COBRA. Enquanto isto ficava calado, o
  // selo dizia "Na cozinha" — verdade pela metade, e a metade que não avisa
  // ninguém de que há comida saindo sem cobrança.
  if (kitchenSurplusQty(item) > 0) {
    return { label: `${item.fired_qty} na cozinha · ${item.qty} na conta`, tone: "warning" };
  }
  switch (item.kitchen_status) {
    case "done":
      return { label: "Pronto", tone: "success" };
    case "cancelled":
      return { label: "Cancelado na cozinha", tone: "destructive" };
    case "in_progress":
      return { label: "Preparando", tone: "neutral" };
    default:
      return { label: "Na cozinha", tone: "neutral" };
  }
}

// Estado, não relatório: com tudo disparado o botão está desabilitado, e o que
// ele precisa dizer é o que aconteceu com estes itens — "Enviado". "Tudo na
// cozinha" descrevia o LUGAR onde as coisas estão, que é assunto do KDS.
const ALL_FIRED_LABEL = "Enviado";

export interface FireBarView {
  /** The channel offers fire, the tab is open, and there are lines. */
  visible: boolean;
  /** `fire_tab` Action label, or the all-fired label. A CONTAGEM não entra
   *  aqui: ela é um badge na tela (número em destaque, colado no rótulo), e
   *  "Enviar itens (1)" dizia o mesmo com menos leitura. */
  label: string;
  unfired: number;
  /** Linhas enviadas que a cozinha ainda não encerrou (`inKitchenCount`). */
  inKitchen: number;
  /** Linhas que a cozinha deu como prontas (`readyCount`). */
  ready: number;
  /** Nothing left to fire, or busy, or the Action is currently disabled. */
  disabled: boolean;
  allFired: boolean;
}

/**
 * The progressive fire button. Visible only when the `fire_tab` Action is
 * present, a tab is open, and the ticket has lines. The label is the Action's
 * own copy (the unfired delta rides along in `unfired`, which the screen shows
 * as a badge); when nothing is left to fire it shows the all-fired state and
 * disables. Honors the Action's `enabled` verbatim.
 */
export function fireBarView(args: {
  items: POSCartItem[];
  affordance: ActionAffordance;
  hasOpenTab: boolean;
  busy: boolean;
}): FireBarView {
  const unfired = unfiredCount(args.items);
  const visible = args.affordance.present && args.hasOpenTab && args.items.length > 0;
  return {
    visible,
    label: unfired ? args.affordance.label : ALL_FIRED_LABEL,
    unfired,
    inKitchen: inKitchenCount(args.items),
    ready: readyCount(args.items),
    disabled: args.busy || !args.affordance.enabled || unfired === 0,
    allFired: allLinesFired(args.items),
  };
}
