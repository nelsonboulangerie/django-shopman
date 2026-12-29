// Presentation — payment screen shaping (spec §2.4, Odoo-style tender injection).
//
// Pure transforms for the payment screen: the method affordances, the tender
// line views, the "remaining/change/covered" math, the cash quick-add presets,
// and the digital payment proof (PIX QR / card checkout link). Zero policy: the
// orchestrator's `review` is authoritative for the total; remaining/change/
// covered here are a UX gate over the operator's tender draft, recomputed live
// so the screen can disable Finalize until the total is covered. The backend
// re-derives and seals everything on review/commit.

import type {
  POSCheckoutContractProjection,
  POSPaymentCollectionProjection,
  POSPaymentMethodProjection,
  POSPaymentResultProjection,
  POSPaymentTenderDraft,
} from "~/types/pos";
import { unplannedOrderNote } from "~/presentation/catalog";
import { formatBRL } from "~/utils/posIntent";
import { formatClock } from "../../../operator-kit/app/presentation/clock";

const PAYMENT_ICONS: Record<string, string> = {
  cash: "lucide:banknote",
  pix: "lucide:qr-code",
  // Três leituras de cartão, dois ícones. `card` (a forma indistinta da loja
  // online, que o balcão não oferece mais) e o CRÉDITO compartilham o cartão
  // clássico; o DÉBITO ganha o ícone de conta, porque o dinheiro sai na hora e é
  // essa a diferença que o operador precisa reconhecer de relance.
  card: "lucide:credit-card",
  credit: "lucide:credit-card",
  debit: "lucide:landmark",
  mixed: "lucide:layers",
  external: "lucide:ellipsis",
  account: "lucide:book-user",
};

/** O método "em conta", que só existe para cliente com conta na casa. */
export const ACCOUNT_METHOD: POSPaymentMethodProjection = { ref: "account", label: "Em conta" };

export function paymentIcon(ref: string): string {
  return PAYMENT_ICONS[ref] || "lucide:wallet";
}

/**
 * Methods the operator can inject as a tender. The derived "mixed" pseudo-method
 * is never a button — the method is derived from the set of tenders, not picked
 * (see `resolvePayment`).
 */
export function injectableMethods(
  methods: POSPaymentMethodProjection[],
  options: { houseAccount?: boolean; salesMode?: "counter" | "order" } = {},
): POSPaymentMethodProjection[] {
  // O modo da venda filtra pelo que a PROJEÇÃO declara (`sales_modes`), nunca por
  // ref cravado aqui: o link é do pedido remoto (Encomendas) e o servidor recusa
  // no Balcão (`link_requires_order_mode`). Sem modo, nada se filtra.
  const { salesMode } = options;
  const base = methods.filter((method) =>
    method.ref !== "mixed"
    && method.ref !== ACCOUNT_METHOD.ref
    && (!salesMode || !method.sales_modes || method.sales_modes.includes(salesMode)),
  );
  // "Em conta" só aparece para cliente com conta na casa: dado opcional faz a
  // tela crescer; sem a flag a opção nem existe (e o servidor recusa de todo jeito).
  return options.houseAccount ? [...base, ACCOUNT_METHOD] : base;
}

// Fallback pt-BR quando o contrato não conhece o ref — o operador nunca deve
// ler um ref cru tipo "external" numa linha de pagamento.
const METHOD_LABEL_FALLBACKS: Record<string, string> = {
  cash: "Dinheiro",
  pix: "Pix",
  card: "Cartão",
  credit: "Crédito",
  debit: "Débito",
  mixed: "Misto",
  external: "Outro meio",
  account: "Em conta",
};

export function methodLabel(ref: string, methods: POSPaymentMethodProjection[]): string {
  return methods.find((method) => method.ref === ref)?.label
    || METHOD_LABEL_FALLBACKS[ref]
    || "Outro meio";
}

export function tenderSumQ(tenders: POSPaymentTenderDraft[]): number {
  return tenders.reduce((sum, tender) => sum + (tender.amount_q || 0), 0);
}

/** Quanto a linha paga da conta: na dividida, a nota maior que a parte paga só a parte, e o resto é troco. */
export function tenderPartQ(tender: POSPaymentTenderDraft): number {
  return Math.min(tender.amount_q || 0, tender._part_q ?? Infinity);
}

/**
 * Amount still due. Can go negative once overpaid (cash change) — clamp at the
 * call site for display. Driven by the authoritative `totalQ` from the review.
 */
export function paymentRemainingQ(tenders: POSPaymentTenderDraft[], totalQ: number): number {
  return totalQ - tenders.reduce((sum, tender) => sum + tenderPartQ(tender), 0);
}

/** Soma das linhas em espécie — a única origem possível de troco. */
export function cashTenderSumQ(tenders: POSPaymentTenderDraft[]): number {
  return tenders.reduce((sum, tender) => sum + (tender.method === "cash" ? tender.amount_q || 0 : 0), 0);
}

/**
 * Troco = o excedente que veio EM DINHEIRO. Somar todas as linhas fazia o PDV
 * anunciar troco por um cartão digitado a mais — numa venda de R$ 42,00 com
 * R$ 5.000,00 na linha do cartão ele mandava devolver R$ 4.958,00 da gaveta.
 * Cartão e Pix cobram o que foi passado na maquininha; não há troco neles.
 */
export function paymentChangeQ(tenders: POSPaymentTenderDraft[], totalQ: number): number {
  const beyondPartQ = tenders.reduce((sum, tender) => sum + (tender.amount_q || 0) - tenderPartQ(tender), 0);
  return Math.min(beyondPartQ + Math.max(0, -paymentRemainingQ(tenders, totalQ)), cashTenderSumQ(tenders));
}

/**
 * Excedente em linhas que NÃO são dinheiro: erro de digitação a corrigir, nunca
 * troco. Alimenta o aviso da tela (o servidor manda o mesmo em `warnings`).
 */
export function nonCashExcessQ(tenders: POSPaymentTenderDraft[], totalQ: number): number {
  const excess = Math.max(0, tenderSumQ(tenders) - totalQ);
  return excess - Math.min(excess, cashTenderSumQ(tenders));
}

/**
 * Troco a partir da maior cédula do Real (R$ 200) é, quase sempre, um zero a mais
 * no recebido: ninguém entrega uma nota de R$ 200 sobrando. O PDV aceitava
 * "recebido R$ 10.000,00" numa venda de R$ 48,60 e mandava dar R$ 9.951,40 de
 * troco sem uma palavra (beta 07/11). A tela pede a confirmação, não recusa: a
 * conta pode estar certa, e quem decide é quem tem o dinheiro na mão.
 */
export const IMPLAUSIBLE_CHANGE_Q = 20000;

export function isImplausibleChange(changeQ: number): boolean {
  return changeQ >= IMPLAUSIBLE_CHANGE_Q;
}

// ── DIVIDIR A CONTA ──────────────────────────────────────────────────
//
// "Somos três, cada um paga o seu." O trilho de tenders já dava conta disso — o
// que faltava era o operador não ter que dividir 99,45 por 3 de cabeça, com os
// três clientes olhando.
//
// A divisão NÃO cria três linhas de uma vez. Ela muda o tamanho da PRÓXIMA
// linha: com "3 pessoas" ligado, tocar em Dinheiro lança um terço, tocar em
// Cartão lança o segundo terço, e assim por diante. É o fluxo do Odoo (pagamento
// parcial sucessivo), com a conta feita pela máquina — e ele compõe com tudo o
// que já existe: cada pessoa escolhe a SUA forma, o teclado continua editando
// qualquer linha, e "Exato" continua fechando o resto.

/** Quantas pessoas a tela oferece com um toque. Acima disso é caso raro. */
export const SPLIT_PRESETS = [2, 3, 4, 5, 6];

/**
 * Quanto vale a próxima linha numa conta dividida em ``count`` pessoas.
 *
 * A distribuição é por acumulação (``round(total·k/n) − round(total·(k−1)/n)``),
 * que é o único jeito de os centavos fecharem SEMPRE: dividir 100,00 por 3 dá
 * 33,34 + 33,33 + 33,33, e nunca 33,33 três vezes com um centavo órfão que o
 * operador teria que caçar.
 *
 * A ÚLTIMA parcela leva o que restou, não a fração nominal. Isso é o que mantém
 * a conta fechada mesmo depois de o operador editar uma linha no teclado — e
 * editar acontece o tempo todo ("esse aqui vai pagar os R$ 50, o resto divide").
 *
 * ``paidCount`` é quantas linhas já existem; ``remainingQ`` é o que falta.
 */
export function splitShareQ(
  totalQ: number,
  count: number,
  paidCount: number,
  remainingQ: number,
): number {
  const restante = Math.max(0, remainingQ);
  if (count <= 1 || restante <= 0) return restante;
  // Última parcela (ou já passou do combinado): fecha a conta.
  if (paidCount >= count - 1) return restante;
  const share =
    Math.round((totalQ * (paidCount + 1)) / count) - Math.round((totalQ * paidCount) / count);
  return Math.min(Math.max(0, share), restante);
}

/**
 * A forma que o sistema lançou sozinha com o total inteiro e ninguém tocou.
 *
 * Tocar num método lança uma linha do tamanho do restante (``_virgin``). Se o
 * cliente diz "vamos dividir" logo depois, essa linha é rascunho, não pagamento:
 * ela vira a parte da primeira pessoa e as prévias dividem o TOTAL. Sem isto a
 * divisão partia de um restante zerado e o modal oferecia "R$ 0,00" para 2 a 6
 * pessoas (beta test de 05/11/2026).
 */
export function splitDraftTender(
  tenders: POSPaymentTenderDraft[],
  totalQ: number,
): POSPaymentTenderDraft | null {
  if (tenders.length !== 1 || totalQ <= 0) return null;
  const only = tenders[0]!;
  return only._virgin && only.amount_q === totalQ ? only : null;
}

/** O restante que a divisão enxerga: a forma-rascunho não conta como paga. */
export function splitBaseRemainingQ(
  tenders: POSPaymentTenderDraft[],
  totalQ: number,
  remainingQ: number,
): number {
  return splitDraftTender(tenders, totalQ) ? totalQ : remainingQ;
}

/**
 * "R$ 33,34 · 1 de 3" — o estado da divisão em uma linha.
 *
 * O operador precisa saber quanto pedir à PESSOA À SUA FRENTE e quantas faltam,
 * e essas duas coisas mudam a cada linha lançada.
 */
export function splitHint(
  totalQ: number,
  count: number,
  paidCount: number,
  remainingQ: number,
): string {
  if (count <= 1) return "";
  const restante = Math.max(0, remainingQ);
  if (restante <= 0) return `Dividido em ${count}. Total coberto.`;
  const proxima = splitShareQ(totalQ, count, paidCount, restante);
  const pessoa = Math.min(paidCount + 1, count);
  // O verbo entra porque esta frase virou a INSTRUÇÃO do rodapé, lida de longe
     // e dita em voz alta ao cliente que está na frente. "R$ 21,00 · pessoa 3 de
     // 3" é etiqueta de mostrador; "Peça R$ 21,00" é o que fazer agora.
  return `Peça ${formatBRL(proxima)} · pessoa ${pessoa} de ${count}`;
}

/** UX gate: at least one tender and the total fully covered. */
export function isPaymentCovered(tenders: POSPaymentTenderDraft[], totalQ: number): boolean {
  return tenders.length > 0 && paymentRemainingQ(tenders, totalQ) <= 0;
}

/**
 * "Troco para quanto?" do dinheiro na entrega: quanto FALTA para o combinado da
 * porta cobrir o total (>0 = o cliente disse um valor menor que o pedido —
 * aviso na tela, nunca bloqueio; o servidor manda o mesmo na review). O campo
 * é opcional: vazio/zero não avisa nada.
 */
export function changeForShortfallQ(changeForQ: number, totalQ: number): number {
  if (!changeForQ || changeForQ <= 0) return 0;
  return Math.max(0, totalQ - changeForQ);
}

export interface TenderLineView {
  method: string;
  label: string;
  icon: string;
  amountQ: number;
  amountDisplay: string;
}

export function tenderLineView(
  tender: POSPaymentTenderDraft,
  methods: POSPaymentMethodProjection[],
): TenderLineView {
  return {
    method: tender.method,
    label: methodLabel(tender.method, methods),
    icon: paymentIcon(tender.method),
    amountQ: tender.amount_q,
    amountDisplay: formatBRL(tender.amount_q),
  };
}

/**
 * As formas que exigem A MAQUININHA — o cartão passa fora do sistema, e o valor
 * é digitado à mão no terminal físico.
 *
 * ⚠️ Esta lista é o interruptor do passo de conferência: quando o TEF da Stone
 * entrar, o terminal passa a receber o valor pela API e a confirmação some
 * daqui, de um lugar só. Não espalhe o par `credit`/`debit` pela tela.
 */
export function machineTenderLines(lines: TenderLineView[]): TenderLineView[] {
  return lines.filter((line) => line.method === "credit" || line.method === "debit");
}

/**
 * O Pix que o OPERADOR atesta — o da venda mista (P1-7).
 *
 * Pix sozinho (ou dividido só em Pix) vai ao provedor, e é ele quem confirma. Na
 * venda mista não há provedor: o cliente paga no QR da casa ou na maquininha, e o
 * servidor só liquida a linha com o gesto "Recebi o Pix" (`pix_confirmed`,
 * recusa `pix_mixed_unconfirmed`). Esta lista decide quem entra nesse gesto.
 */
export function attestedPixLines(lines: TenderLineView[]): TenderLineView[] {
  const mixed = new Set(lines.map((line) => line.method)).size > 1;
  return mixed ? lines.filter((line) => line.method === "pix") : [];
}

export interface PaymentConfirmView {
  title: string;
  description: string;
  cta: string;
}

/**
 * O último degrau antes de validar: o que o operador confere com as próprias
 * mãos. A maquininha (digitar o valor) e o Pix da venda mista (ver o dinheiro
 * entrar) são o mesmo gesto de conferência, num diálogo só, e o botão diz
 * exatamente o que ele afirma.
 */
export function paymentConfirmView(options: { machine: number; pix: number }): PaymentConfirmView {
  if (options.pix && !options.machine) {
    return {
      title: "Confira o Pix",
      description: "Veja no app do banco ou na maquininha se o valor entrou.",
      cta: "Recebi o Pix",
    };
  }
  if (options.pix) {
    return {
      title: "Confira o pagamento",
      description: "Passe o cartão na maquininha e veja se o Pix entrou.",
      cta: "Cobrei e recebi o Pix",
    };
  }
  return {
    title: "Cobre na maquininha",
    description: "Digite este valor na maquininha e passe o cartão do cliente.",
    cta: "OK, cobrei na maquininha",
  };
}

const PROVIDER_CONFIRMED_METHODS = new Set(["pix", "link", "card"]);

/**
 * A cobrança fica esperando o PROVEDOR (Pix ou link da venda inteira)? Então o
 * dinheiro ainda não entrou quando a venda valida, e a encomenda só vai à
 * cozinha quando ele entrar (`lifecycle._on_paid`).
 */
export function chargeWaitsForProvider(options: {
  collection: "terminal" | "on_delivery";
  methods: string[];
}): boolean {
  if (options.collection !== "terminal") return false;
  const methods = new Set(options.methods);
  const [only] = [...methods];
  return methods.size === 1 && !!only && PROVIDER_CONFIRMED_METHODS.has(only);
}

/**
 * A gêmea de `preorder_fired_unpaid`: encomenda que JÁ está na cozinha não
 * valida com Pix ou link pendentes. A cozinha trabalharia para um pagamento que
 * talvez não venha.
 */
export function firedPreorderBlocksPendingCharge(options: {
  salesMode?: "counter" | "order";
  anyFired: boolean;
  collection: "terminal" | "on_delivery";
  methods: string[];
}): boolean {
  return options.salesMode === "order" && options.anyFired && chargeWaitsForProvider(options);
}

/**
 * A cédula como o operador a chama: "R$ 50", não "R$ 50,00".
 *
 * Centavo em nota é ruído — não existe cédula quebrada, e o `,00` repetido seis
 * vezes num trilho estreito rouba a largura de que os rótulos precisam. Um
 * preset quebrado (se o contrato da loja trouxer um) volta ao formato cheio: aí
 * o centavo é informação.
 */
export function cashNoteLabel(q: number): string {
  return q % 100 === 0 ? `R$ ${Math.trunc(q / 100)}` : formatBRL(q);
}

// The Brazilian cash notes, in cents — the fallback when the channel contract
// does not carry a denomination set. These are the bills the customer hands
// over: tapping a note ADDS it to the received amount (Odoo's +10/+20/+50
// pattern), so two R$50 notes = two taps; "Limpar" resets.
const BRL_CASH_NOTES_Q = [200, 500, 1000, 2000, 5000, 10000];

/**
 * O trilho de cédulas do checkout, vindo do CONTRATO
 * (`cash_tender_delta_presets_q`, só valores positivos) — policy mora na
 * Projection, nunca na tela. Sem contrato (ou vazio), as cédulas BR padrão.
 */
export function cashNotesQ(contract: POSCheckoutContractProjection | null = null): number[] {
  const presets = contract?.cash_tender_delta_presets_q;
  const positive = Array.isArray(presets) ? presets.filter((value) => Number.isFinite(value) && value > 0) : [];
  return positive.length ? positive : BRL_CASH_NOTES_Q;
}

/**
 * Collections offered for the current fulfillment type (e.g. on-delivery vs terminal).
 *
 * Encomenda de OUTRO dia não oferece "Na retirada" (D-041, decisão 3: "KISS"):
 * vale a regra de 28/08, "encomenda cobra antes". Na K16 os R$ 2.747,00 de 200
 * baguetes ficaram para a retirada, sem cobrança e sem gerente. O servidor recusa
 * o mesmo (`pay_at_pickup_other_day`); aqui a opção simplesmente não aparece.
 */
export function collectionsForFulfillment(
  collections: POSPaymentCollectionProjection[],
  fulfillmentType: string,
  salesMode?: "counter" | "order",
  otherDay = false,
): POSPaymentCollectionProjection[] {
  return collections.filter((collection) =>
    collection.fulfillment_types.includes(fulfillmentType as "pickup" | "delivery")
    && !(collection.ref === "on_delivery" && fulfillmentType === "pickup" && (salesMode !== "order" || otherDay)),
  );
}

// ── O LASTRO DA ENCOMENDA (WP-E2, D-041) ──────────────────────────────────
//
// A encomenda para outro dia promete o que a fornada da data cobre. Na K16 a
// Caixa prometeu 200 baguetes contra 22 planejadas, e a tela só mostrava uma
// ressalva recolhida. Os números vêm do servidor (`/pos/schedule/` na linha,
// `review.preorder_over_plan` no Validar); a tela só os diz.

/** Quantidade na língua do balcão: `22`, `0,5`. */
function qtyText(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(3))).replace(".", ",");
}

/** `2026-11-17` → `17/11`. */
function dayMonth(iso: string): string {
  const [, month, day] = String(iso || "").split("-");
  return day && month ? `${day}/${month}` : "";
}

export interface PlanLineFact {
  text: string;
  /** O pedido desta linha passa do que o lote da data ainda tem sem encomenda:
   *  o Validar vai pedir o gerente. */
  over: boolean;
  /** A data ainda não tem lote planejado do item: vira pedido à Produção, e
   *  nada pede o gerente (WP-E3, D2). */
  unplanned?: boolean;
}

/** O que do lote ainda está sem encomenda, nunca maior que o planejado. */
function unclaimedOf(planned: number, unclaimed: number): number {
  return Math.min(planned, Math.max(0, unclaimed));
}

/**
 * O fato da linha da encomenda: "22 planejadas para 17/11". Quando outras
 * encomendas já prometeram parte do lote, o que sobra dele vem junto ("22
 * planejadas para 17/11, 12 ainda sem encomenda"), porque é contra isso que o
 * pedido é medido. A régua é só o lote planejado PARA a data: a sobra de hoje não
 * lastreia encomenda (dono, 18/11/2026). Sem lote planejado informado, nada.
 *
 * O servidor manda os dois zeros quando a data ainda não tem lote planejado do
 * item (WP-E3): a linha diz "Ainda sem lote planejado para 30/11: vira pedido à
 * Produção", e não passa do plano (não há plano a passar; D2).
 */
export function planLineFact(
  qty: number,
  backing: { planned_qty: number; unclaimed_qty: number } | null | undefined,
  dateIso: string,
): PlanLineFact | null {
  if (!backing) return null;
  const day = dayMonth(dateIso);
  if (day && backing.planned_qty === 0) return { text: unplannedOrderNote(dateIso), over: false, unplanned: true };
  const planned = Number(backing.planned_qty) || 0;
  if (!day || planned <= 0) return null;
  const unclaimed = unclaimedOf(planned, Number(backing.unclaimed_qty) || 0);
  let text = `${qtyText(planned)} planejadas para ${day}`;
  if (unclaimed < planned) text += `, ${qtyText(unclaimed)} ainda sem encomenda`;
  return { text, over: (Number(qty) || 0) > unclaimed };
}

/** Os números de uma linha acima do plano: "200 pedidas, 22 planejadas para 17/11". */
export function overPlanNumbers(line: {
  requested_qty: number;
  planned_qty: number;
  unclaimed_qty: number;
  date: string;
}): string {
  const day = dayMonth(line.date);
  const planned = Number(line.planned_qty) || 0;
  const unclaimed = unclaimedOf(planned, Number(line.unclaimed_qty) || 0);
  const base = `${qtyText(Number(line.requested_qty) || 0)} pedidas, ${qtyText(planned)} planejadas${day ? ` para ${day}` : ""}`;
  return unclaimed < planned ? `${base} (${qtyText(unclaimed)} ainda sem encomenda)` : base;
}

/**
 * O aviso que trava o Validar quando a encomenda passa do plano, com o produto e
 * os dois números. É também o que o gerente lê no diálogo antes de liberar.
 */
export function overPlanSummary(
  lines: Array<{ name: string; requested_qty: number; planned_qty: number; unclaimed_qty: number; date: string }> | null | undefined,
): string {
  return (lines ?? []).map((line) => `${line.name}: ${overPlanNumbers(line)}.`).join(" ");
}

/**
 * A CONSEQUÊNCIA da escolha "quando cobrar", em uma frase que o operador repete
 * ao cliente. O texto anterior explicava o MECANISMO (provedor, confirmação,
 * filipeta) e o dono não entendeu o que ele queria dizer.
 */
export function orderPaymentGuidance(options: {
  salesMode?: "counter" | "order";
  fulfillmentType: "pickup" | "delivery";
  collection: "terminal" | "on_delivery";
  methods: string[];
}): string {
  if (options.salesMode !== "order") return "";
  if (options.collection === "on_delivery") {
    return options.fulfillmentType === "pickup"
      ? "Sem cobrança agora: recebe no balcão quando o cliente buscar."
      : "Sem cobrança agora: o entregador recebe e o Gestor registra.";
  }
  if (options.methods.some((method) => ["pix", "card", "link"].includes(method))) {
    return "Cobra agora. Pix e link ficam pendentes até o provedor confirmar.";
  }
  return "Cobra agora, no balcão.";
}

/** "No balcão" · "Na retirada" · "Na entrega" — cabe no botão e diz QUANDO. */
export function paymentCollectionLabel(
  collection: POSPaymentCollectionProjection,
  salesMode?: "counter" | "order",
  fulfillmentType: "pickup" | "delivery" = "delivery",
): string {
  if (collection.ref !== "on_delivery") return salesMode === "order" ? "No balcão" : collection.label;
  return fulfillmentType === "pickup" ? "Na retirada" : "Na entrega";
}

export type PaymentProofTone = "info" | "warning" | "success" | "danger" | "neutral";

const PROOF_TONES: Record<string, PaymentProofTone> = {
  pending: "info",
  unavailable: "warning",
  error: "danger",
};

export interface PaymentProofView {
  method: string;
  icon: string;
  amountDisplay: string;
  status: string;
  tone: PaymentProofTone;
  message: string;
  /** Render-ready `<img src>` for the PIX QR (data URI or http), or "". */
  qrCodeSrc: string;
  copyPaste: string;
  checkoutUrl: string;
  isPix: boolean;
  isCard: boolean;
  /** Link de pagamento: a URL é para ENTREGAR ao cliente, não para abrir aqui. */
  isLink: boolean;
  /** Has gateway data worth surfacing (QR / copy-paste / checkout link). */
  hasProof: boolean;
  /** "amanhã às 9h" — até quando o LINK vale, dito como o operador diz ao
   *  cliente. Só o link: o Pix tem o próprio relógio na tela (polling). */
  expiresDisplay: string;
}

const DIAS_CURTOS = ["dom.", "seg.", "ter.", "qua.", "qui.", "sex.", "sáb."];

/**
 * "hoje às 18h" / "amanhã às 9h" / "sáb. 6/9 às 14h" — quando o link vence.
 *
 * Sem prazo dito, "o link parou de funcionar" vira ligação para o balcão. O
 * prazo é o MESMO que o pedido e o gateway carregam (`payment.expires_at`);
 * aqui só se traduz para a frase que o operador fala ao telefone: "hoje" e
 * "amanhã" por nome, e do dia seguinte em diante o dia da semana, que é o que
 * o cliente pergunta. Minuto só aparece quando não é cheio ("9h30").
 *
 * `now` entra por parâmetro para a função ser pura (e testável em qualquer dia).
 */
export function paymentDeadlineLabel(iso: string, now: Date = new Date()): string {
  if (!iso) return "";
  const deadline = new Date(iso);
  if (Number.isNaN(deadline.getTime())) return "";
  const hora = formatClock(deadline);
  // Dias entre as MEIAS-NOITES locais: "amanhã" é o dia civil seguinte, não
  // "daqui a 24 h" — às 23h, um link que vence às 0h30 já é "amanhã".
  const startOfDay = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const dias = Math.round((startOfDay(deadline) - startOfDay(now)) / 86_400_000);
  if (dias === 0) return `hoje às ${hora}`;
  if (dias === 1) return `amanhã às ${hora}`;
  return `${DIAS_CURTOS[deadline.getDay()]} ${deadline.getDate()}/${deadline.getMonth() + 1} às ${hora}`;
}

/**
 * Normalize the gateway QR field into an `<img src>`. Efi returns the QR as a
 * base64 PNG (sometimes already a data URI); pass through http(s)/data URIs and
 * wrap a bare base64 payload. Empty in, empty out.
 */
export function qrCodeSrc(qrCode: string): string {
  if (!qrCode) return "";
  if (qrCode.startsWith("data:") || qrCode.startsWith("http")) return qrCode;
  return `data:image/png;base64,${qrCode}`;
}

/**
 * Shape the close_sale `payment` result into a render-ready proof, or null when
 * there is nothing to show (cash, or a digital method without gateway data).
 *
 * PCI SAQ A: the screen only DISPLAYS the gateway's QR / copy-paste / checkout
 * link — it never captures card data. The webhook is the authoritative return.
 */
export function paymentProofView(
  result: POSPaymentResultProjection | null | undefined,
  now: Date = new Date(),
): PaymentProofView | null {
  if (!result || !result.method) return null;
  const method = result.method;
  // Só quem gera PROVA REMOTA tem comprovante para mostrar: o Pix (QR + copia e
  // cola), o `card` da loja online e o LINK do pedido remoto (URL hospedada).
  // Crédito e débito do balcão não passam por gateway nenhum — a maquininha é
  // física e o comprovante é o papel que ela imprime.
  if (method !== "pix" && method !== "card" && method !== "link") return null;
  const qrSrc = qrCodeSrc(result.qr_code || "");
  const copyPaste = result.copy_paste || "";
  const checkoutUrl = result.checkout_url || "";
  return {
    method,
    icon: paymentIcon(method),
    amountDisplay: result.amount_display || "",
    status: result.status || "",
    tone: PROOF_TONES[result.status || ""] || "neutral",
    message: result.message || "",
    qrCodeSrc: qrSrc,
    copyPaste,
    checkoutUrl,
    isPix: method === "pix",
    isCard: method === "card",
    // O LINK é para ENTREGAR, não para abrir aqui. O `card` da loja online abre
    // o checkout numa aba — faz sentido lá, onde quem está na frente da tela é
    // quem compra. No balcão quem está na frente é o OPERADOR: abrir a página de
    // pagamento no PDV significaria ele digitando o cartão do cliente, que é
    // exatamente o que a maquininha existe para não acontecer.
    // O que ele precisa é passar a URL adiante — pelo QR que o cliente aponta o
    // celular, ou copiada para o WhatsApp.
    isLink: method === "link",
    hasProof: Boolean(qrSrc || copyPaste || checkoutUrl),
    expiresDisplay: method === "link" ? paymentDeadlineLabel(result.expires_at || "", now) : "",
  };
}


/** A TECLA de cada forma de pagamento — a primeira letra do rótulo, derivada do
 *  CONTRATO e não fixa no código: a casa pode renomear "Dinheiro" ou ganhar uma
 *  forma nova sem que a tela invente atalho errado.
 *
 *  Colisão não vira surpresa: quem chegar primeiro fica com a letra, e o segundo
 *  simplesmente não tem atalho (melhor sem tecla do que com uma que dispara a
 *  linha errada com o cliente na frente). Acento é normalizado — "Cartão" começa
 *  com C, e o teclado do balcão não tem "Ç" fácil.
 */
/**
 * A TECLA DE CADA FORMA — mapa explícito, por `ref`.
 *
 * ⚠️ Ela era DERIVADA da inicial do rótulo, e a derivação morreu no dia em que o
 * balcão passou a distinguir crédito de débito: "Dinheiro" e "Débito" disputam o
 * D, "Cartão" e "Crédito" disputam o C. O desempate era a ordem da lista — quem
 * chegasse depois ficava mudo, sem nada na tela dizendo por quê.
 *
 * As letras foram escolhidas para não colidirem e para caberem na cabeça:
 *
 *   R  Dinheiro   (de Reais — o D já é do débito)
 *   P  Pix
 *   C  Crédito
 *   D  Débito
 *   L  Link de pagamento
 *
 * Formas que o mapa não conhece caem na inicial, como antes: é o caso de "Em
 * conta" (E), que só aparece para cliente com conta na casa. Colisão com uma
 * letra já tomada deixa a forma sem atalho — o botão continua lá.
 */
const METHOD_KEYS: Record<string, string> = {
  cash: "R",
  pix: "P",
  credit: "C",
  debit: "D",
  link: "L",
  card: "C",
};

/**
 * LETRAS COM DONO FORA DAS FORMAS DE PAGAMENTO — e por isso proibidas aqui.
 *
 * F (CPF na nota), I (nota impressa) e M (nota por e-mail) são as três perguntas
 * da seção Nota fiscal, e o operador as digita no mesmo checkout. A inicial do
 * rótulo é o caminho de quem não está no `METHOD_KEYS`, então bastaria a casa
 * cadastrar uma forma "Fiado" para o F trocar de dono em silêncio: o operador
 * apertaria a tecla do CPF e lançaria uma forma de pagamento, com o cliente na
 * frente.
 *
 * Reservar deixa a forma SEM atalho — o mesmo destino de qualquer colisão, e o
 * botão continua na tela.
 */
const RESERVED_KEYS = new Set(["F", "I", "M"]);

export function methodShortcuts(
  methods: POSPaymentMethodProjection[],
): Record<string, string> {
  const taken = new Set<string>();
  const out: Record<string, string> = {};
  for (const method of methods) {
    const letter = METHOD_KEYS[method.ref] || (method.label || method.ref)
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .trim()
      .charAt(0)
      .toUpperCase();
    if (!/^[A-Z]$/.test(letter) || RESERVED_KEYS.has(letter) || taken.has(letter)) continue;
    taken.add(letter);
    out[method.ref] = letter;
  }
  return out;
}
