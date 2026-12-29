// Presentation — tela de resultado pós-venda.
//
// Transforms puros da tela que sucede o Validar: o título (caloroso quando há
// cliente vinculado), o troco congelado e a decisão de avanço (auto-avanço
// curto e Enter). Zero política de dinheiro: o troco chega CONGELADO do
// fechamento (`result.changeQ`, capturado pelo usePosSale) — aqui só se decide
// como a tela se comporta com ele.

import type { PaymentProofView } from "~/presentation/payment";
import type { PosFiscalState, POSPaymentDeliveryProjection } from "~/types/pos";
import type { PosReceiptSnapshot } from "~/presentation/receipt";
import type { SplitChange } from "~/presentation/splitBill";
import { firstName } from "~/presentation/customerDisplay";
import { formatBRL } from "~/utils/posIntent";

export type PixPollStatus = "idle" | "polling" | "paid" | "expired";

/**
 * O resultado congelado da venda fechada — nasce no `submitSale` (usePosSale) e
 * fica de pé enquanto a tela de resultado existe. `changeQ` é o troco capturado
 * no instante do commit (o cart reseta logo depois): uma fonte só para o palco
 * do operador, a tela do cliente e o recibo.
 */
export interface PosSaleResultSnapshot {
  salesMode?: "counter" | "order";
  orderRef: string;
  /** Link do pedido no Gestor de Pedidos (orders app). */
  nextUrl: string;
  payment: PaymentProofView | null;
  paymentDelivery?: POSPaymentDeliveryProjection | null;
  receipt: PosReceiptSnapshot;
  fiscalExpected: boolean;
  /** Onde a NFC-e está AGORA. Vem do close; sem ele, deriva de `fiscalExpected`
   *  (`resolveFiscalState`). Promovida pela própria tela quando o 409 da bobina
   *  vira 200 (`authorized`) e quando o Pix confirma (`awaiting_payment` →
   *  `queued`). */
  fiscalState: PosFiscalState;
  /** Troco que SAIU DA GAVETA nesta venda, em centavos. Zero na cobrança na
   *  entrega/retirada: o dinheiro ainda não entrou, e o herói "Confira o troco"
   *  travava Enter e auto-avanço por um troco que ninguém tinha em mãos. */
  changeQ: number;
  /** Conta dividida: o troco de quem pagou por último e o que os outros já levaram. */
  splitChange?: SplitChange;
  /** Troco que o entregador/balcão vai LEVAR para o hand-off (cobrança na
   *  entrega/retirada) — informativo, sem herói e sem travar a tela. */
  courierChangeQ?: number;
  /** O cliente pediu a nota IMPRESSA? Congelado aqui porque o carrinho já
   *  zerou quando a nota autoriza — e é dela que a impressão automática vive. */
  wantsPrintedInvoice: boolean;
  /** ENCOMENDA: como e quando o pedido será recebido, congelados no commit —
   *  é o que o operador lê de volta ao cliente antes de desligar o telefone. */
  fulfillmentLabel?: string;
  scheduleLabel?: string;
  /** O Pix não foi pago e o servidor já cancelou a venda: não há pedido onde receber. */
  saleCancelled?: boolean;
  /** Cancelada depois de algum dinheiro entrar: há devolução a conferir. */
  cancelledAfterPayment?: boolean;
  /** O prazo do Pix passou e o servidor não disse o fim: ninguém recebe sem conferir. */
  pixOutcomeUnknown?: boolean;
  /** Venda feita SEM CONEXÃO: guardada na fila do dispositivo, ainda sem pedido
   *  no servidor. `orderRef` é o rótulo local ("Sem conexão 3F2A"). */
  offline?: { capturedAt: string; id: string; sentOrderRef?: string };
}

/**
 * A LEITURA DE VOLTA da encomenda: "Retirada · sáb, 20/09, 10:00 às 10:30".
 *
 * Só existe no modo encomenda — na venda de balcão o pedido já foi entregue na
 * mão. Congelada no `result` porque o carrinho zera logo depois do commit, e a
 * tela de resultado é a última chance de o operador confirmar em voz alta o
 * combinado com o cliente na frente (ou ao telefone).
 */
export function orderReadback(result: Pick<PosSaleResultSnapshot, "salesMode" | "fulfillmentLabel" | "scheduleLabel">): { fulfillment: string; schedule: string } | null {
  if (result.salesMode !== "order") return null;
  const fulfillment = (result.fulfillmentLabel || "").trim();
  const schedule = (result.scheduleLabel || "").trim();
  if (!fulfillment && !schedule) return null;
  return { fulfillment, schedule };
}

/**
 * A PRÓXIMA AÇÃO da tela de resultado (P2-31 do mapa de cenários): o CTA diz o
 * que vem a seguir no mesmo modo. Encomenda registrada puxa outra encomenda (a
 * mesma "Nova encomenda" da seção Encomendas); venda puxa outra venda. A volta
 * ao quadro de comandas continua no F2, para os dois.
 */
export function nextActionLabel(salesMode: PosSaleResultSnapshot["salesMode"], pixPending: boolean): string {
  const base = salesMode === "order" ? "Nova encomenda" : "Nova venda";
  return pixPending ? `${base} mesmo assim` : base;
}

/** O papel da encomenda, com o verbo inteiro: o mesmo rótulo do detalhe da encomenda. */
export function orderTicketLabel(printing: boolean): string {
  return printing ? "Imprimindo…" : "Imprimir Via Pedido";
}

export interface SaleResultAdvanceInputs {
  /** Troco congelado no fechamento, em centavos. 0 = pagamento exato/digital. */
  changeQ: number;
  payment: PaymentProofView | null;
  pixStatus: PixPollStatus;
  /** ENCOMENDA: a tela é a leitura de volta ao cliente — Enter não a dispensa. */
  salesMode?: "counter" | "order";
}

/**
 * O estado fiscal que a tela usa quando o servidor ainda não fala `fiscal_state`:
 * nota esperada = "na fila" (ela ainda não existe no instante do fechamento);
 * não esperada = nada a imprimir.
 */
export function resolveFiscalState(
  response: { fiscal_state?: PosFiscalState | null; fiscal_expected?: boolean | null },
): PosFiscalState {
  if (response.fiscal_state) return response.fiscal_state;
  return response.fiscal_expected ? "queued" : "not_expected";
}

/**
 * O rótulo curto do estado da NFC-e — chip das Últimas vendas e da tela de resultado.
 *
 * ⚠️ `not_expected` é o COMPORTAMENTO PADRÃO da casa (nota só quando pedem: nota,
 * CPF ou comprovante), não um defeito. "NFC-e não solicitada" diz o fato em português
 * claro e sem alarme (dono, 07/11/2026). NÃO
 * "revogada": no vocabulário fiscal isso é nota que existiu e foi desfeita. Todos os
 * estados falam o MESMO texto da pill do Gestor de Pedidos (`order_queue._FISCAL_PILL`).
 * O alarme fica com quem merece (`failed`), e o chip continua neutro (`not_requested`
 * em `PosRecentSales`). Se o cliente voltar pedindo, o "Solicitar NFC-e…" sai da mesma
 * lista, com gerente.
 */
export function fiscalStateLabel(state: PosFiscalState): string {
  switch (state) {
    case "authorized": return "NFC-e autorizada";
    case "queued": return "NFC-e em emissão";
    case "awaiting_payment": return "NFC-e sai quando o pagamento confirmar";
    case "awaiting_pickup": return "NFC-e sai na retirada";
    case "awaiting_delivery": return "NFC-e sai na entrega";
    case "failed": return "NFC-e não autorizada";
    case "not_issued": return "Sem NFC-e: o pedido foi cancelado";
    default: return "NFC-e não solicitada";
  }
}

export type DanfeOffer =
  | { kind: "print"; label: "Imprimir DANFE" }
  | { kind: "queued"; label: "NFC-e em emissão…" }
  | { kind: "awaiting_payment"; label: "NFC-e sai quando o pagamento confirmar" }
  | { kind: "awaiting_handoff"; label: "NFC-e sai na retirada" | "NFC-e sai na entrega" }
  | { kind: "failed"; label: "NFC-e não autorizada. Em Últimas vendas, toque em Reprocessar NFC-e." }
  | null;

/**
 * O que a tela OFERECE sobre a DANFE — por existência da nota, não por previsão.
 *
 * O botão "Imprimir DANFE" aparecia por `fiscalExpected`, e o endpoint responde
 * 409 até a SEFAZ autorizar (no Pix, durante toda a espera): o operador tocava e
 * lia um erro por uma nota que ainda não existia. Só `authorized` ganha o botão
 * vivo; `queued` mostra o botão desabilitado (a impressão automática promove
 * quando o 409 vira 200); `awaiting_payment` e `failed` dizem o próximo passo.
 * Encomenda paga antes (`awaiting_pickup`/`awaiting_delivery`) não tem DANFE
 * agora: o papel do pagamento é o recibo, e a frase diz QUANDO a nota sai.
 */
export function danfeOffer(state: PosFiscalState): DanfeOffer {
  switch (state) {
    case "authorized": return { kind: "print", label: "Imprimir DANFE" };
    case "queued": return { kind: "queued", label: "NFC-e em emissão…" };
    case "awaiting_payment": return { kind: "awaiting_payment", label: "NFC-e sai quando o pagamento confirmar" };
    case "awaiting_pickup": return { kind: "awaiting_handoff", label: "NFC-e sai na retirada" };
    case "awaiting_delivery": return { kind: "awaiting_handoff", label: "NFC-e sai na entrega" };
    case "failed": return { kind: "failed", label: "NFC-e não autorizada. Em Últimas vendas, toque em Reprocessar NFC-e." };
    default: return null;
  }
}

/**
 * Onde está a DANFE que a venda pediu. Um estado por pedido, e todo pedido
 * termina em `sent` ou `failed`: nunca some no meio do caminho. `sent` é o que
 * dá para afirmar hoje: o agente entregou os bytes à fila da impressora.
 */
export type DanfePaperState =
  | { kind: "waiting" }
  | { kind: "printing" }
  | { kind: "sent"; confirmed: boolean }
  | { kind: "failed"; reason: string };

/** O botão que reimprime a via, o mesmo em todo aviso de papel do PDV. */
export const PAPER_REPRINT_LABEL = "Imprimir de novo";

/** O gesto do papel sem confirmação, o mesmo para toda via do PDV. */
const PAPER_CHECK_GESTURE = `Confira se o papel saiu; se não saiu, toque em ${PAPER_REPRINT_LABEL}.`;

/**
 * O tom da linha do papel: `ok` só com papel confirmado; `check` (atenção) quando a
 * impressora não confirma; `failed` quando não saiu. `check` e `failed` levam o
 * Imprimir de novo.
 */
export type DanfePaperTone = "info" | "ok" | "check" | "failed";

/** O que se diz de uma via na impressora: a frase e o tom, uma fonte só no PDV. */
export type PaperNotice = { text: string; tone: Exclude<DanfePaperTone, "info"> };

/** As três frases de uma via: impressa, entregue sem confirmação (sujeito e verbo) e não saiu. */
export interface PaperSays { printed: string; sent: string; notOut: string }

/**
 * A via que o agente entregou. "Impresso" só com o papel confirmado pela impressora;
 * sem confirmação não é sucesso: o fato e o gesto (olhar a bobina; se não saiu,
 * Imprimir de novo). `sent` é o sujeito com o verbo ("Recibo enviado à impressora").
 */
export function paperSentNotice(confirmed: boolean, says: Pick<PaperSays, "printed" | "sent">): PaperNotice {
  return confirmed
    ? { text: says.printed, tone: "ok" }
    : { text: `${says.sent}, sem confirmação de papel. ${PAPER_CHECK_GESTURE}`, tone: "check" };
}

/** A via que não saiu: o motivo inteiro, com o ponto final uma vez só. */
export function paperFailedNotice(notOut: string, reason: string): PaperNotice {
  const sentence = /[.!?]$/.test(reason) ? reason : `${reason}.`;
  return { text: `${notOut}: ${sentence}`, tone: "failed" };
}

/** O fim de uma impressão, dito igual em toda via: entregue (com ou sem papel confirmado) ou não saiu. */
export function paperOutcomeNotice(outcome: { status: string; detail: string; confirmed?: boolean }, says: PaperSays): PaperNotice {
  if (outcome.status === "printed") return paperSentNotice(Boolean(outcome.confirmed), says);
  return paperFailedNotice(says.notOut, outcome.detail || "a impressora do balcão não respondeu");
}

/**
 * "DANFE impressa." só com o papel confirmado pela impressora. Sem confirmação não
 * é sucesso: a frase diz o gesto (olhar a bobina; se não saiu, Imprimir de novo).
 */
export function danfeSentText(confirmed: boolean, orderRef = ""): string {
  return paperSentNotice(confirmed, danfeSays(orderRef)).text;
}

/** As frases da DANFE na impressora; sem pedido, as da linha da tela do pedido. */
export function danfeSays(orderRef = ""): PaperSays {
  const danfe = orderRef ? `DANFE de ${orderRef}` : "DANFE";
  return { printed: `${danfe} impressa.`, sent: `${danfe} enviada à impressora`, notOut: `A ${danfe} não saiu na impressora` };
}

/** As frases do recibo na impressora; sem pedido, as da linha da tela do pedido. */
export function receiptSays(orderRef = ""): PaperSays {
  const of = orderRef ? ` de ${orderRef}` : "";
  return { printed: `Recibo${of} impresso.`, sent: `Recibo${of} enviado à impressora`, notOut: `O recibo${of} não saiu na impressora` };
}

/**
 * A linha do papel na tela de resultado: o operador vê na hora onde está a DANFE
 * que a venda pediu. "Impressa" só quando a impressora confirmou o papel.
 * Esperando a nota, o botão da DANFE já diz "NFC-e em emissão…": sem linha.
 */
export function danfePaperLine(state: DanfePaperState | null): { text: string; tone: DanfePaperTone } | null {
  if (!state || state.kind === "waiting") return null;
  if (state.kind === "printing") return { text: "Enviando a DANFE à impressora…", tone: "info" };
  if (state.kind === "sent") return paperSentNotice(state.confirmed, danfeSays());
  return paperFailedNotice(danfeSays().notOut, state.reason);
}

/**
 * A Via Recibo que a pessoa pediu na bobina, depois que o agente a entregou. O mesmo
 * tratamento do papel da DANFE (#5638): "impresso" só com o papel confirmado; sem
 * confirmação, atenção com o gesto e o Imprimir de novo, na linha da tela do pedido.
 */
export type ReceiptPaperState = { confirmed: boolean };

export function receiptPaperLine(state: ReceiptPaperState | null): { text: string; tone: DanfePaperTone } | null {
  if (!state) return null;
  return paperSentNotice(state.confirmed, receiptSays());
}

/** "Troco a separar: R$ 58" — a linha discreta da cobrança na entrega; "" sem troco. */
export function courierChangeLine(courierChangeQ: number | undefined): string {
  return courierChangeQ && courierChangeQ > 0 ? `Troco a separar: ${formatBRL(courierChangeQ)}` : "";
}

/**
 * O TÍTULO SEGUE O ESTADO DO DINHEIRO — e o selo segue o título.
 *
 * ⚠️ "Venda concluída" e o obrigado nominal são AFIRMAÇÃO sobre o dinheiro.
 * O Pix pendente — QR na tela, polling vivo, nada na conta — passava por aqui
 * como sucesso: check verde, título em corpo 3xl e o nome do cliente no
 * vocativo, enquanto o próprio CTA da tela já dizia "Nova venda mesmo assim".
 * O operador entregava o pão e ia atender o próximo.
 *
 * Com cliente vinculado o obrigado é nominal (frase completa, com ponto e
 * maiúscula); sem, a confirmação seca. Agradecer por um pagamento que não
 * chegou é a parte que mais convence o operador de que ele chegou — por isso o
 * vocativo só existe no estado assentado.
 */
export function saleResultTitle(
  customerName: string,
  payment: PaymentProofView | null = null,
  pixStatus: PixPollStatus = "idle",
  saleCancelled = false,
): string {
  if (saleCancelled) return "Venda cancelada";
  // Cobrança falhada não recebe frase de despedida: a venda existe, o dinheiro
  // não entrou, e o título é a primeira coisa que o operador lê.
  if (paymentFailed(payment)) return "Venda registrada, cobrança não criada";
  if (pixAwaiting(payment, pixStatus)) return "Aguardando Pix";
  // O Pix venceu sem pagar: a venda existe e o dinheiro não entrou. O aviso da
  // tela diz o quê e traz o botão; o título só não pode afirmar o contrário.
  if (pixUnpaid(payment, pixStatus)) return "Venda registrada";
  const nome = firstName(customerName);
  return nome ? `Venda concluída. Obrigado, ${nome}!` : "Venda concluída";
}

/**
 * O título da BARRA DO TOPO na tela de resultado: o mesmo estado do título da
 * tela, sem o obrigado nominal (a barra é curta e fica na periferia da visão).
 *
 * ⚠️ A barra não pode discordar da tela. Ela tinha uma regra própria, e com o
 * Pix vencido dizia "Venda concluída" em cima de "Venda registrada" (auditoria
 * do #2918, captura a 375 px). Agora deriva de `saleResultTitle`.
 */
export function saleResultBarTitle(
  salesMode: PosSaleResultSnapshot["salesMode"],
  payment: PaymentProofView | null,
  pixStatus: PixPollStatus,
  saleCancelled = false,
): string {
  if (saleCancelled) return salesMode === "order" ? "Encomenda cancelada" : "Venda cancelada";
  if (paymentFailed(payment)) return "Cobrança não criada";
  if (salesMode === "order") return "Encomenda registrada";
  return saleResultTitle("", payment, pixStatus);
}

/**
 * O SELO da tela de resultado, em três estados — nunca dois.
 *
 * `settled` é o único que acende verde, porque o verde é a afirmação de que o
 * dinheiro entrou. `awaiting` é neutro (a venda existe, a cobrança está de pé,
 * a confirmação não chegou) e `failed` é o alarme de sempre.
 */
export function saleResultTone(
  payment: PaymentProofView | null,
  pixStatus: PixPollStatus,
): "failed" | "awaiting" | "settled" {
  if (paymentFailed(payment)) return "failed";
  if (pixUnpaid(payment, pixStatus)) return "failed";
  if (pixAwaiting(payment, pixStatus)) return "awaiting";
  return "settled";
}

/**
 * A COBRANÇA FALHOU — o gateway recusou, ou não devolveu nada exibível.
 *
 * ⚠️ Isto não é detalhe de status: a venda COMMITOU (pedido criado, linha no
 * livro-caixa) e o dinheiro NÃO foi cobrado. Foi assim que o Pix do balcão
 * sumia em silêncio: o gateway devolvia 403, `hasProof` ficava falso, o bloco
 * da prova não renderizava, e a tela mostrava o check verde de "Venda
 * concluída" e se fechava sozinha em 5 s. O operador via uma venda paga onde
 * ninguém tinha cobrado nada.
 */
export function paymentFailed(payment: PaymentProofView | null): boolean {
  const status = payment?.status || "";
  return status === "error" || status === "unavailable";
}

/** Pix com prova na tela e confirmação ainda não chegada (polling vivo). */
export function pixAwaiting(payment: PaymentProofView | null, pixStatus: PixPollStatus): boolean {
  return Boolean(payment?.isPix && payment?.hasProof) && pixStatus === "polling";
}

/**
 * O Pix VENCEU sem pagar (expirado, cancelado ou passou do prazo de espera).
 *
 * A venda fechou e o QR não vale mais: o PDV não gera outro Pix para uma venda
 * fechada, e o pagamento se acerta no pedido, no Gestor. Até 20/11/2026 a tela
 * caía aqui no verde de "Venda concluída", com o QR morto ainda à mostra.
 */
export function pixUnpaid(payment: PaymentProofView | null, pixStatus: PixPollStatus): boolean {
  return Boolean(payment?.isPix && payment?.hasProof) && pixStatus === "expired";
}

/**
 * O que a tela diz quando o Pix acabou sem pagamento. Cancelada, mandar "receber de
 * outra forma e acertar no pedido" poria dinheiro na gaveta por um pedido que já não
 * recebe: a saída é vender de novo. De pé (a Cozinha já começou), o valor segue em aberto.
 */
export function pixUnpaidNotice(
  result: Pick<PosSaleResultSnapshot, "saleCancelled" | "cancelledAfterPayment" | "pixOutcomeUnknown" | "salesMode" | "payment">,
): { title: string; body: string } {
  if (result.saleCancelled) {
    const order = result.salesMode === "order";
    if (result.cancelledAfterPayment) {
      return {
        title: `A ${order ? "encomenda" : "venda"} foi cancelada depois de paga.`,
        body: "Confira a devolução no pedido, no Gestor, antes de cobrar de novo.",
      };
    }
    return {
      title: `O Pix não foi pago e a ${order ? "encomenda" : "venda"} foi cancelada.`,
      body: `Nada foi cobrado. Se o cliente ainda quer levar, ${order ? "monte a encomenda" : "faça a venda"} de novo.`,
    };
  }
  if (result.pixOutcomeUnknown) {
    return {
      title: "O Pix não foi confirmado.",
      body: "Confira o pedido no Gestor antes de receber: sem pagamento, ele é cancelado no prazo, e aí a venda se faz de novo.",
    };
  }
  return {
    title: "O Pix não foi confirmado.",
    body: `${result.payment?.amountDisplay ?? ""} segue em aberto. Receba de outra forma e acerte o pagamento no pedido.`.trim(),
  };
}

/**
 * A recusa do Cancelar venda (tela de resultado e últimas vendas), do envelope da
 * casa: o motivo e a saída (`message` + `recovery`), como a recusa do cupom e a da
 * venda interrompida. Só a recusa do gerente fica com a saída sozinha: o diálogo do
 * PIN segue aberto e a saída já diz o que refazer. Vazio sem frase do servidor.
 */
export function cancelSaleRefusalText(failure: { code?: string; message?: string; recovery?: string } | null | undefined): string {
  if (failure?.code === "manager_approval_invalid" || failure?.code === "manager_approval_required") {
    return failure.recovery || failure.message || "";
  }
  return [failure?.message, failure?.recovery].filter(Boolean).join(" ");
}

/** Troco pronto para exibir; "" quando não há troco. */
/**
 * O selo do cabeçalho para os Pix ainda abertos fora da tela de resultado. Um só
 * selo, de altura fixa, por mais que haja: com um, diz o pedido; com vários, a
 * contagem, e os pedidos vão inteiros no `title`. `null` = nenhum Pix aberto.
 */
export function pendingPixBadge(orderRefs: readonly string[]): { label: string; title: string } | null {
  if (orderRefs.length === 0) return null;
  if (orderRefs.length === 1) {
    return { label: `Pix aguardando · ${orderRefs[0]}`, title: `Pix do pedido ${orderRefs[0]} aguardando confirmação` };
  }
  return {
    label: `${orderRefs.length} Pix aguardando`,
    title: `Pix aguardando confirmação nos pedidos ${orderRefs.join(", ")}`,
  };
}

/** O troco a entregar agora: na conta dividida, só o de quem pagou por último. */
export const changeNowQ = (result: { changeQ: number; splitChange?: SplitChange }): number => result.splitChange?.nowQ ?? result.changeQ;

export function changeDisplay(changeQ: number): string {
  return changeQ > 0 ? formatBRL(changeQ) : "";
}

export const AUTO_ADVANCE_SECONDS = 5;

/**
 * Auto-avanço para a próxima venda: só quando NADA na tela pede gesto.
 *
 * - Troco a conferir → NUNCA: a tela não some sozinha em cima do dinheiro.
 * - Pix aguardando ou expirado → NUNCA: prova pendente/não resolvida não é
 *   descartada em silêncio (sair exige toque explícito).
 * - COBRANÇA FALHADA → NUNCA: a venda ficou sem cobrança, e essa é a única
 *   tela que diz isso. Sair dali é decisão de quem vai cobrar de outro jeito.
 * - LINK DE PAGAMENTO → NUNCA: a URL existe para ser COPIADA e mandada ao
 *   cliente. Uma tela que se fecha sozinha em cima do único lugar onde aquele
 *   link aparece não é auto-avanço, é perda: o pedido fica aguardando um
 *   pagamento que ninguém pediu, e recuperar a URL exige ir ao gestor.
 * - `prefers-reduced-motion` → desliga a contagem (a tela espera o toque).
 *
 * Retorna os segundos da contagem, ou 0 = não avança sozinho.
 */
export function autoAdvanceSeconds(
  inputs: SaleResultAdvanceInputs & { reducedMotion: boolean },
): number {
  if (inputs.reducedMotion) return 0;
  if (inputs.changeQ > 0) return 0;
  if (paymentFailed(inputs.payment)) return 0;
  if (inputs.payment?.isPix && inputs.payment.hasProof && inputs.pixStatus !== "paid") return 0;
  if (inputs.payment?.isLink && inputs.payment.hasProof) return 0;
  return AUTO_ADVANCE_SECONDS;
}

/**
 * Enter avança? Nunca com troco pendente de confirmação (o Enter que validou a
 * venda não pode engolir a tela do troco) nem com Pix ainda aguardando — nesses
 * dois casos sair é gesto deliberado no CTA (ou F2).
 */
export function enterAdvances(inputs: SaleResultAdvanceInputs): boolean {
  // ENCOMENDA: a tela é a leitura de volta ("era sábado, não sexta") e a saída
  // das fichas. O Enter que validou não pode engoli-la por hábito — sair é F2
  // ou o CTA, como o auto-avanço já não corre aqui.
  if (inputs.salesMode === "order") return false;
  if (inputs.changeQ > 0) return false;
  // O Enter que validou a venda não pode passar por cima do aviso de que a
  // cobrança não foi criada.
  if (paymentFailed(inputs.payment)) return false;
  if (pixAwaiting(inputs.payment, inputs.pixStatus)) return false;
  // Nem por cima do aviso de que o Pix venceu sem pagar: o mesmo motivo da
  // cobrança não criada, a venda ficou com o dinheiro em aberto.
  if (pixUnpaid(inputs.payment, inputs.pixStatus)) return false;
  // Mesmo motivo do auto-avanço: o Enter que validou a venda não pode engolir a
  // tela onde o link mora. Sair dali é gesto deliberado no CTA (ou F2).
  if (inputs.payment?.isLink && inputs.payment.hasProof) return false;
  return true;
}

export interface CardMachineRefundDue {
  amount_display: string;
  method_label: string;
}

/**
 * O que a tela diz depois de cancelar a venda. Paga na maquininha, cancelar não devolve o
 * dinheiro ao cartão: a tela diz o estorno a fazer AGORA, com o cliente na frente. Uma frase
 * só para as duas portas do cancelamento (tela de resultado e Últimas vendas).
 */
export function cancelledSaleNotice(
  refund: CardMachineRefundDue | null | undefined,
  done: string,
): { tone: "success" | "warning"; title: string; description: string; duration?: number } {
  if (!refund) return { tone: "success", title: "Venda cancelada", description: done };
  return {
    tone: "warning",
    title: "Venda cancelada. Falta estornar na maquininha",
    description: `Estorne ${refund.amount_display} no ${refund.method_label}, na maquininha. Depois toque em Estornei na maquininha, no Caixa.`,
    duration: 15000,
  };
}
