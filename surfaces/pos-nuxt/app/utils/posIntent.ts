import type { POSCartItem, POSIntentCartState, POSPaymentTenderDraft, Action } from "~/types/pos";
import { POS_SALE_INTENT_VERSION } from "~/generated/posContract";
import { lineAmountQ, weighedIntent } from "~/presentation/weighed";
import { optionsIntent } from "~/presentation/productOptions";
import { normalizeCouponCode } from "~/presentation/coupon";

export { POS_SALE_INTENT_VERSION };

// `formatBRL` mora no operator-kit: é a MESMA formatação em toda superfície de
// operador, e era ela que prendia o diálogo de autorização do gerente ao PDV.
// Repassado daqui — e não duplicado — para os call sites do PDV seguirem
// intactos com uma implementação só. Ver `operator-kit/app/utils/money.ts`.
export { formatBRL } from "../../../operator-kit/app/utils/money";



export function cartTotalQ(items: POSCartItem[]): number {
  return items.reduce((sum, item) => sum + lineAmountQ(item.price_q, item), 0);
}

/**
 * A identidade de uma linha nova do carrinho — `L-` + 8 caracteres.
 *
 * Quem gera é o CLIENTE, e é isto que sustenta o modelo: duas linhas do mesmo
 * SKU precisam nascer distintas aqui, na tela, no instante do toque. Deduzir a
 * identidade do SKU (como era) fazia "mais um chá" virar `qty: 2` numa linha já
 * disparada — o servidor deduplicava por `line_id` e a cozinha nunca via o
 * segundo. O servidor preserva o id que recebe.
 *
 * O formato é curto de propósito (cabe num log e num payload de comanda) e
 * estável: `crypto.randomUUID` quando existe, relógio + aleatório quando não.
 */
export function newLineId(): string {
  const random = globalThis.crypto?.randomUUID?.().replace(/-/g, "")
    ?? `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return `L-${random.slice(0, 8)}`;
}

export function moneyInputToQ(value: string): number {
  const raw = String(value || "").trim();
  const normalized = raw.includes(",") ? raw.replace(/\./g, "").replace(",", ".") : raw;
  const parsed = Number.parseFloat(normalized);
  return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed * 100) : 0;
}

export function qToMoneyInput(amountQ: number): string {
  return (Math.max(0, amountQ) / 100).toFixed(2).replace(".", ",");
}

export interface ResolvedPayment {
  paymentMethod: string;
  paymentTenders: POSPaymentTenderDraft[];
  tenderedQ: number | null;
}

/**
 * Map operator-injected tender lines onto the backend payment contract (Odoo-style:
 * no "mixed" selection — you inject amounts in different forms; the method is derived).
 * - A single cash tender covering the total → single-cash path, so overpayment becomes
 *   change (tendered_q). The backend rejects overpay inside the tenders list, so
 *   cash change only exists for a lone cash payment.
 * - A single non-cash tender → just the method; the backend builds the tender from the
 *   total (no need to replay a tender line — and the spec forbids replaying saved ones).
 * - Two or more tenders → "mixed" with the lines (they must sum to the total).
 */
export function resolvePayment(tenders: POSPaymentTenderDraft[], totalQ: number): ResolvedPayment {
  const only = tenders.length === 1 ? tenders[0] : undefined;
  if (only) {
    if (only.method === "cash" && only.amount_q >= totalQ) {
      return { paymentMethod: "cash", paymentTenders: [], tenderedQ: only.amount_q };
    }
    return { paymentMethod: only.method, paymentTenders: [], tenderedQ: null };
  }
  if (tenders.length >= 2) {
    // Strip internal fields (e.g. `_virgin`) — the intent carries only the contract shape.
    const clean = tenders.map((t) => ({
      method: t.method,
      amount_q: t.amount_q,
      collection: t.collection,
      ...(t.reference ? { reference: t.reference } : {}),
      ...(t.method === "pix" && t.pix_confirmed ? { pix_confirmed: true } : {}),
    }));
    return { paymentMethod: "mixed", paymentTenders: clean, tenderedQ: null };
  }
  return { paymentMethod: "", paymentTenders: [], tenderedQ: null };
}

/**
 * O fechamento leva o total que a tela MOSTROU (`expected_total_q`, D42).
 *
 * Campo à parte, de propósito: no lançamento único não-dinheiro o contrato manda
 * só o método (`resolvePayment`), e nenhuma linha de pagamento muda de valor por
 * causa dele. O servidor recalcula; diferente, recusa a venda sem fechar nada
 * (`total_changed`). Mesmo nome do checkout da loja.
 */
export function withExpectedTotal(
  intent: Record<string, unknown>,
  expectedTotalQ: number,
): Record<string, unknown> {
  return { ...intent, expected_total_q: Math.max(0, Math.round(expectedTotalQ)) };
}

/** A recusa do fechamento que diz "o total que a tela mostrou não é mais este". */
export function isTotalChangedRefusal(code: string | undefined): boolean {
  return code === "total_changed";
}

export function actionHref(
  actions: Action[] | undefined,
  ref: string,
  fallback: string,
): string {
  return actions?.find((action) => action.ref === ref)?.href || fallback;
}

export function concreteActionHref(
  actions: Action[] | undefined,
  ref: string,
  fallback: string,
  params: Record<string, string>,
): string {
  let href = actionHref(actions, ref, fallback);
  for (const [key, value] of Object.entries(params)) {
    href = href.replace(`{${key}}`, encodeURIComponent(value));
  }
  return href;
}

export function buildPosSaleIntent(
  state: POSIntentCartState,
  intentVersion = POS_SALE_INTENT_VERSION,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    intent_version: intentVersion || POS_SALE_INTENT_VERSION,
    tab_ref: state.tabRef,
    tab_session_key: state.tabSessionKey,
    expected_revision: state.expectedRevision,
    items: state.items.map((item) => ({
      // A identidade viaja SEMPRE. Sem ela o servidor gerava um id novo a cada
      // save e perdia o vínculo com o ticket de KDS já disparado — era por isso
      // que ele precisava adivinhar qual linha era qual pelo SKU.
      line_id: item.line_id,
      sku: item.sku,
      name: item.name,
      qty: item.qty,
      unit_price_q: item.price_q,
      // A ETIQUETA viaja junto porque a review precisa dela para aplicar a mesma
      // regra do kernel ("maior desconto ganha"): sem saber o preço de tabela,
      // ela media o desconto manual da linha contra o preço já descontado e
      // prometia abatimento que a venda não dava.
      ...(typeof item.list_price_q === "number" ? { list_price_q: item.list_price_q } : {}),
      notes: item.notes,
      // Linha pesada: vai o que o operador DIGITOU (etiqueta ou peso). O peso
      // de verdade e o preço do quilo o servidor resolve pelo catálogo.
      ...(item.weighed ? { weighed: weighedIntent(item.weighed) } : {}),
      // Escolhas no produto: só `{group, ref}`. Preço e nome o servidor relê do
      // catálogo (o `unit_price_q` acima já soma os acréscimos, por cortesia).
      ...(item.options?.length ? { options: optionsIntent(item.options) } : {}),
      ...(item.discount && item.discount.value > 0
        ? {
            discount: {
              // O formato viaja: "percent" (0-100) ou "fixed" (reais por
              // unidade). Era fixo em "percent", e um desconto em R$ subia como
              // percentual — R$ 2,00 virava 2%.
              type: item.discount.type || "percent",
              value: item.discount.value,
              reason: item.discount.reason,
            },
          }
        : {}),
    })),
    ...(state.salesMode ? { sales_mode: state.salesMode } : {}),
    fulfillment_type: state.fulfillmentType,
    payment_method: state.paymentMethod,
    payment_collection: state.paymentCollection,
    // Emitir ou não NÃO sobe daqui: é decisão da regra no servidor. O sinal do
    // balcão é o CPF pedido, que já viaja em `customer_tax_id`.
    receipt_channels: state.receiptChannels || [],
    client_request_id: state.clientRequestId,
  };

  if (state.customerName.trim()) payload.customer_name = state.customerName.trim();
  if (state.customerRef.trim()) payload.customer_ref = state.customerRef.trim();
  if (state.customerPhone.trim()) payload.customer_phone = state.customerPhone.replace(/\D/g, "");
  if (state.customerTaxId.trim()) payload.customer_tax_id = state.customerTaxId.replace(/\D/g, "");
  // O CPF da NOTA viaja em campo próprio: pedir documento na nota não é
  // cadastrar documento de cliente, e o checkout pode pedir outro (o do marido,
  // o da empresa) sem redefinir a identidade de ninguém.
  if (state.invoiceTaxId.trim()) payload.fiscal_tax_id = state.invoiceTaxId.replace(/\D/g, "");
  if (state.customerEmail.trim()) payload.customer_email = state.customerEmail.trim();
  if (state.customerMemoryAction.trim()) payload.customer_memory_action = state.customerMemoryAction.trim();

  // QUANDO — fato do PEDIDO, e por isso FORA do bloco de entrega.
  //
  // Estas duas linhas moravam lá dentro, e era o terceiro portão do mesmo
  // mal-entendido (os outros dois eram do servidor: a review não respondia para
  // retirada, e o commit descartava as chaves). O operador combinava quinta às
  // 10h para retirar, a tela mostrava "Amanhã, 10:00 às 10:30" — e o intent
  // subia sem data nenhuma. O pedido nascia para hoje, calado.
  if (state.deliveryDate.trim()) payload.delivery_date = state.deliveryDate.trim();
  if (state.deliveryTimeSlot.trim()) payload.delivery_time_slot = state.deliveryTimeSlot.trim();

  if (state.fulfillmentType === "delivery") {
    payload.delivery_address = state.deliveryAddress.trim();
    payload.delivery_address_structured = {
      ...state.deliveryAddressStructured,
      complement: state.deliveryComplement.trim() || state.deliveryAddressStructured.complement,
      delivery_instructions: state.deliveryInstructions.trim() || state.deliveryAddressStructured.delivery_instructions,
    };
    // A TAXA não viaja daqui. Quem a resolve é o motor de entrega do servidor
    // (zona de CEP → faixa de distância → frete grátis por valor), o mesmo que a
    // loja usa. O que sobe é só a EXCEÇÃO que o operador assumiu — e ela só
    // existe quando ele a declara: `null` significa "resolva", nunca "zero".
    if (state.deliveryFeeOverrideQ !== null) {
      payload.delivery_fee_override_q = Math.max(0, state.deliveryFeeOverrideQ);
    }
  }

  if (state.orderNotes.trim()) payload.order_notes = state.orderNotes.trim();
  // Comer aqui ou levar (#3193): fato do balcão; a encomenda diz o recebimento.
  if (state.salesMode !== "order") payload.counter_service = state.counterService;
  if (state.paymentMethod === "mixed" && state.paymentTenders.length) payload.payment_tenders = state.paymentTenders;
  if (state.splitBill) payload.split_bill = state.splitBill;
  if (
    state.paymentMethod === "cash"
    && state.paymentCollection === "terminal"
    && state.tenderedQ !== null
    && state.tenderedQ > 0
  ) {
    payload.tendered_q = state.tenderedQ;
  }
  // "Troco para quanto?" só existe no dinheiro pendente para o hand-off
  // (entrega ou retirada) — fora dele o servidor descarta; aqui nem viaja.
  if (
    state.paymentCollection === "on_delivery"
    && state.changeForQ > 0
  ) {
    payload.change_for_q = state.changeForQ;
  }
  if (state.receiptEmail.trim()) payload.receipt_email = state.receiptEmail.trim();
  // A ORDEM só viaja quando há o que guardar. Mandar "grave" sobre campo vazio
  // é ruído, e o servidor a descartaria de qualquer jeito.
  if (state.saveReceiptContact && state.receiptEmail.trim()) payload.save_receipt_contact = true;
  if (state.saveReceiptTaxId && state.invoiceTaxId.trim()) {
    payload.save_receipt_tax_id = true;
    // A reconfirmação só faz sentido acompanhando a ordem que ela confirma.
    // Sem ela o servidor recusa a SOBRESCRITA do documento do cadastro — a
    // gêmea da fricção que a tela cobra antes de deixar a ordem sair daqui.
    if (state.saveReceiptTaxIdConfirmed) payload.save_receipt_tax_id_confirmed = true;
  }
  if (state.receiptIdentityChoices?.length) payload.receipt_identity_choices = state.receiptIdentityChoices;
  if (state.manualDiscount) payload.manual_discount = state.manualDiscount;
  // O cupom vai como o operador digitou, normalizado; quem confere e aplica é o servidor.
  const couponCode = normalizeCouponCode(state.couponCode);
  if (couponCode) payload.coupon_code = couponCode;
  // ⚠️ A assinatura do gerente NÃO mora no intent. Este corpo é o mesmo que vai
  // a `tabs/save`, a `sale/review`, ao guarda do fechamento incerto
  // (`localStorage`) e à fila sem conexão (IndexedDB): com o PIN aqui, ele ficava
  // em claro no navegador (P1-4). Só o POST do fechamento leva a assinatura, e
  // só enquanto o retrato que o gerente viu ainda é o da tela (`approvalPortrait`).

  return payload;
}

/** O que o gerente assinou: a comanda, os itens, o desconto e a forma. */
export interface ApprovalPortraitInput {
  tabRef: string;
  tabSessionKey: string;
  items: POSCartItem[];
  discountType: string;
  discountValue: string;
  paymentCollection: string;
  paymentTenders: POSPaymentTenderDraft[];
  customerRef: string;
  deliveryFeeOverrideQ: number | null;
  /** A data da encomenda: o plano que o gerente viu é o desta data (WP-E2). */
  deliveryDate?: string;
}

/**
 * O RETRATO de uma autorização do gerente (P0-1, WP-E1): a assinatura vale para
 * este retrato e para nenhum outro. Qualquer mudança no desconto, nos itens, na
 * forma de pagamento, na comanda, no cliente (a conta na casa mede o limite
 * dele) ou na data da encomenda (o plano da data, WP-E2) dá outro retrato, e a
 * assinatura antiga deixa de valer.
 *
 * Fica de fora o que o servidor carimba depois (preço de tabela, preço cobrado),
 * o texto que não mexe em valor (nome, observação, motivo do desconto) e o que a
 * própria cobrança acrescenta à forma ("Recebi o Pix", referência): mudar isso
 * não muda o que o gerente viu, e pedir de novo por isso seria só atrito.
 */
export function approvalPortrait(input: ApprovalPortraitInput): string {
  const discountValue = Number(String(input.discountValue || "").replace(",", ".").replace(/[^0-9.]/g, "")) || 0;
  return JSON.stringify({
    tab: [input.tabRef || "", input.tabSessionKey || ""],
    items: input.items.map((item) => [
      item.line_id,
      item.sku,
      item.qty,
      item.weighed ? weighedIntent(item.weighed) : null,
      item.options?.length ? optionsIntent(item.options) : null,
      item.discount && item.discount.value > 0 ? [item.discount.type || "percent", item.discount.value] : null,
    ]),
    discount: discountValue > 0 ? [input.discountType, discountValue] : null,
    payment: [
      input.paymentCollection,
      input.paymentTenders.map((tender) => [tender.method, tender.amount_q, tender.collection]),
    ],
    customer: input.customerRef || "",
    deliveryFee: input.deliveryFeeOverrideQ,
    deliveryDate: input.deliveryDate || "",
  });
}
