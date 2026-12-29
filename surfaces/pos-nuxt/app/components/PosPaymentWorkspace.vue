<script setup lang="ts">
// Payment screen (spec §2.4) — "Conta + Instrumento". Two stable zones, no modes
// that pop in and out:
//   LEFT  (a Conta)       — the charge: the sale total as a stable hero (never
//                           collapses to zero) + one adaptive live readout
//                           (Faltam → Troco → Pronto) + the tender lines, which
//                           accumulate and are editable. Split lives here.
//   RIGHT (o Instrumento) — always present: the method tiles (tap = lança o que
//                           falta na forma) + a persistent numpad that edits the
//                           SELECTED tender + cash cédulas as the cash nuance.
//
// The numpad is universal (every tender, not just cash) — which is exactly what
// split payment needs. Zero arithmetic of policy: total/remaining/change/coverage
// come from the composable (authoritative review via `presentation/payment`).
// This screen renders intent; it does not compute.
import type {
  POSAddressAutocompleteProjection,
  POSCartItem,
  POSCheckoutContractProjection,
  POSCheckoutOptionProjection,
  POSCustomerLookupProjection,
  POSCustomerSearchResult,
  POSFulfillmentOptionProjection,
  POSManagerProjection,
  POSPaymentCollectionProjection,
  POSPaymentConstraintsProjection,
  POSPaymentMethodProjection,
  POSPaymentTenderDraft,
  POSSaleReviewProjection,
  SavedAddressProjection,
  StructuredAddressProjection,
} from "~/types/pos";
import type { ManagerApproval } from "~/composables/usePosCashSession";
import { formatBRL, moneyInputToQ } from "~/utils/posIntent";
import { exceedsPaymentConstraint, pixProviderTestConstraint } from "~/presentation/paymentConstraints";
import {
  cashNotesQ as contractCashNotesQ,
  cashNoteLabel,
  collectionsForFulfillment,
  overPlanSummary,
  orderPaymentGuidance,
  paymentCollectionLabel,
  injectableMethods as toInjectableMethods,
  attestedPixLines,
  chargeWaitsForProvider,
  firedPreorderBlocksPendingCharge,
  machineTenderLines,
  methodShortcuts,
  isImplausibleChange,
  nonCashExcessQ,
  paymentConfirmView,
  paymentIcon,
  SPLIT_PRESETS,
  tenderLineView,
} from "~/presentation/payment";
import { ownerByLine, divideInto, splitChange, sumQ, type SplitPart } from "~/presentation/splitBill";
import { firedKitchenQty, kitchenHandoffNote, kitchenSurplusQty, unfiredCount } from "~/presentation/kitchen";
import { lineQtyLabel, lineUnits } from "~/presentation/weighed";
import { deliveryFeeWaiverShort } from "~/presentation/deliveryFeeWaiver";
import {
  lineDiscountBadge,
  lineListTotalDisplay,
  lineTotalQ,
} from "~/presentation/lineDiscounts";
import { managerAuthReason } from "../../../operator-kit/app/presentation/managerAuth";
import type { CustomerDecision, ServerConflictCandidate } from "~/presentation/customerDecision";
import { maskTaxId, taxIdEcho as taxIdEchoFor } from "~/presentation/taxId";
import { receiptRequestEmits, receiptRequestNote } from "~/presentation/receiptRequest";
import {
  receiptContactArmed,
  receiptContactChecked,
  receiptSaveOffers,
  receiptSaveSummary,
} from "~/presentation/receiptContact";
import { resolveWindowLabel, scheduledNeedsCustomer, scheduleLabel, selectedWindowConflict } from "~/presentation/schedule";
import type { PosBalanceCharge } from "~/presentation/balanceCharge";
import { toast } from "vue-sonner";

const props = defineProps<{
  /**
   * RECEBER O SALDO de uma encomenda ("Receber e entregar", EXCELENCIA-PDV WP-E5).
   * Gesto de dinheiro tem UMA tela (dono, 16/11/2026): é esta mesma, com o saldo
   * que o servidor apurou como total, as mesmas formas, cédulas, Exato, divisão e
   * conferência do troco alto. Some o que é da VENDA (desconto, nota, itens da
   * comanda); a coluna do pedido mostra a encomenda. Ausente = a venda.
   */
  balance?: PosBalanceCharge | null;
  /**
   * A comanda pode mandar à cozinha AGORA (a Action `fire_tab` da projeção): a linha
   * da cozinha abre e oferece "Enviar agora" para o que ainda não foi.
   */
  canFireNow?: boolean;
  /** Para onde vai à cozinha cada SKU ao finalizar (`kitchenBoundSkus`). Ausente = todos. */
  kitchenStations?: Record<string, string>;
  salesMode?: "counter" | "order";
  tabDisplay: string;
  items: POSCartItem[];
  hasOpenTab: boolean;
  fulfillmentOptions: POSFulfillmentOptionProjection[];
  paymentMethods: POSPaymentMethodProjection[];
  paymentConstraints?: POSPaymentConstraintsProjection;
  paymentCollections: POSPaymentCollectionProjection[];
  checkoutContract: POSCheckoutContractProjection | null;
  addressAutocomplete: POSAddressAutocompleteProjection | null;
  customerLookup: POSCustomerLookupProjection | null;
  customerRef?: string;
  searchResults: POSCustomerSearchResult[];
  searchBusy: boolean;
  /** A última busca de cliente falhou: a frase do porquê ("Não consegui buscar…"). */
  searchError?: string;
  /** O cliente associado foi criado agora (resolve just-in-time). */
  customerResolvedNew?: boolean;
  /** Rascunho dos padrões do cliente NOVO — mora no shell, o modal só lê. */
  newCustomerPrefs?: { cpf_na_nota?: boolean; email_receipt?: boolean };
  /** A escolha pendente do operador (conflito/correção de contato). */
  customerDecision?: CustomerDecision | null;
  customerMergeBusy?: boolean;
  customerReleaseBusy?: boolean;
  review: POSSaleReviewProjection | null;
  discountTypes: POSCheckoutOptionProjection[];
  discountReasons: POSCheckoutOptionProjection[];
  discountType: "percent" | "fixed";
  discountValue: string;
  discountReason: string;
  /** O cupom aplicado na venda (vazio = nenhum). O saldo da encomenda não tem cupom. */
  couponCode?: string;
  /** A recusa do último cupom tentado: o motivo e o que fazer. */
  couponRefusal?: string;
  /**
   * O gerente assinou O QUE ESTÁ NA TELA (o retrato de `usePosSale`). Muda o
   * desconto, um item ou a forma, e isto volta a `false` sozinho: a tela pede
   * o gerente de novo, com o valor novo (P0-1). O PIN não passa por aqui.
   */
  managerApproved: boolean;
  /** Quem assinou (nome da lista de gerentes): a venda autorizada diz quem a
   *  autorizou (#2666). Vazio enquanto ninguém assinou este retrato. */
  managerApprovedBy?: string;
  managerApprovalError: string;
  /** A autorização do gerente (PIN ou crachá) está sendo conferida no servidor (`checkManager`). */
  managerCheckBusy?: boolean;
  /** Quem pode assinar a exceção. Vazio = o diálogo cai no campo livre. */
  managers: POSManagerProjection[];
  /** Quem CONTINUA operando depois da assinatura do gerente. Ver OperatorManagerAuth. */
  operatorName?: string;
  fulfillmentType: "pickup" | "delivery";
  fulfillmentConfirmed?: boolean;
  paymentCollection: "terminal" | "on_delivery";
  paymentTenders: POSPaymentTenderDraft[];
  /** Em quantas pessoas a conta está dividida (0 = sem divisão). */
  splitCount: number;
  /** Quantas partes já foram lançadas — é o que separa "armado" de "em uso". */
  splitPaidCount: number;
  /** "R$ 33,15 · pessoa 1 de 3" — quanto pedir a quem está na frente. */
  splitNote: string;
  splitParts?: SplitPart[];
  selectedTenderIndex: number;
  selectedTenderMethod: string;
  /** Conta interna do pagamento (review viva → total retido → estimativa local).
   *  NUNCA vai para a tela como total: sem `review`, o total está em cálculo. */
  paymentTotalQ: number;
  paymentRemainingQ: number;
  paymentChangeQ: number;
  paymentCovered: boolean;
  customerName: string;
  customerPhone: string;
  customerTaxId: string;
  /** O CPF PEDIDO para a nota desta venda (o cadastro empresta o inicial). */
  invoiceTaxId: string;
  wantsCpfOnInvoice: boolean;
  customerEmail: string;
  deliveryAddress: string;
  deliveryAddressStructured: StructuredAddressProjection;
  /** O endereço acabou de ser tirado da entrega e ainda dá para devolver. */
  canRestoreAddress?: boolean;
  deliveryStreetNumber: string;
  deliveryNeighborhood: string;
  deliveryComplement: string;
  deliveryInstructions: string;
  deliveryDate: string;
  deliveryTimeSlot: string;
  /** A exceção da taxa, quando o operador a assume (ligada por `deliveryFeeOverride`). */
  deliveryFeeOverrideInput: string;
  deliveryFeeOverride: boolean;
  /** A taxa RESOLVIDA pelo servidor, e de onde ela veio. A tela mostra; não decide. */
  deliveryFeeQ: number;
  deliveryFeeSource: string;
  deliveryDistanceKm: number | null;
  /** Janelas do dia escolhido, já anotadas com a prontidão do carrinho. */
  deliverySlots: Array<{ ref: string; label: string; enabled?: boolean; reason?: string }>;
  /** Ainda não há resposta sobre as janelas (a review está a caminho). */
  /** Os slots canônicos da casa (rótulo real de `slot-09` quando a grade do
   *  dia ainda não chegou). Opcional: a página passa, o teste pode omitir. */
  canonicalDeliverySlots?: Array<{ ref: string; label: string }>;
  deliverySlotsPending: boolean;
  /** A data que vale — a escolhida, ou o hoje que o servidor devolveu. */
  deliveryDateEffective: string;
  /** O hoje da LOJA, e as datas que ela realmente opera. */
  scheduleToday: string;
  scheduleAvailableDates: string[];
  /** O item que segura o pedido, e a que horas ele libera. */
  scheduleBottleneckName: string;
  scheduleReadyAt: string;
  /** A busca das janelas falhou — terceiro estado, não é "carregando". */
  scheduleFailed: boolean;
  /** Última data encomendável (Admin: `max_preorder_days`). */
  scheduleMaxDate: string;
  /** "Troco para quanto?" do dinheiro na entrega (entrada livre em reais). */
  changeForInput: string;
  orderNotes: string;
  receiptChannels: string[];
  receiptEmail: string;
  /** A ORDEM de guardar o contato do comprovante no cadastro. `null` = o
   *  operador ainda não tocou, e vale o padrão da oferta. */
  saveReceiptContact: boolean | null;
  saveReceiptTaxId: boolean | null;
  /** A SEGUNDA palavra sobre o CPF divergente — sem ela o intent não grava. */
  confirmReceiptTaxId?: boolean;
  loading: boolean;
  lookupBusy: boolean;
  /** A última revisão FALHOU (rede). Sem isto, a tela ficava com o botão
   *  desabilitado e o spinner de "Atualizando…" para sempre. */
  reviewFailed?: boolean;
  /** Por que a revisão falhou, dito pelo servidor ou pela rede. */
  reviewFailureReason?: string;
  /**
   * A venda não segue AGORA: sem rede, com a venda sem conexão desligada na
   * loja. Validar fica travado com esta razão escrita abaixo.
   */
  saleBlockedReason?: string;
}>();

const emit = defineEmits<{
  /** Mandar à cozinha agora o que ainda não foi (o mesmo `fireTab` da comanda). */
  fireNow: [];
  "update:discountType": ["percent" | "fixed"];
  "update:discountValue": [string];
  "update:discountReason": [string];
  /** Aplicar o cupom digitado (o servidor confere e a revisão refaz o total). */
  applyCoupon: [string];
  removeCoupon: [];
  "update:fulfillmentType": ["pickup" | "delivery"];
  "update:fulfillmentConfirmed": [boolean];
  "update:paymentCollection": ["terminal" | "on_delivery"];
  addTender: [string];
  removeTender: [number];
  setSplitCount: [number];
  /**
   * Confere o gerente ANTES de seguir (beta test de 05/11/2026), pelo PIN
   * (`{username, pin}`) ou pelo crachá (`{badge}`): o diálogo só fecha com `done(true)`. Recusado, ele fica aberto com o erro.
   * Quem guarda a assinatura (na memória, presa ao retrato) é o `usePosSale`.
   * `note`: o motivo que o gerente escreveu ao liberar a encomenda acima do plano
   * (opcional, #3688); só vai quando o diálogo mostrou linhas acima do plano.
   */
  checkManager: [ManagerApproval & { note?: string }, (ok: boolean) => void];
  /** O diálogo do gerente fechou sem assinar: o erro velho não volta na próxima abertura. */
  managerAuthDismissed: [];
  selectTender: [number];
  /** Numpad edits the SELECTED tender; decimal entry (reais first, comma → centavos). */
  tenderDigit: [string];
  tenderComma: [];
  tenderBackspace: [];
  tenderClear: [];
  tenderAdd: [number];
  tenderExact: [];
  "update:customerName": [string];
  "update:customerPhone": [string];
  "update:customerTaxId": [string];
  "update:invoiceTaxId": [string];
  "update:wantsCpfOnInvoice": [boolean];
  "update:customerEmail": [string];
  "update:deliveryAddress": [string];
  "update:deliveryAddressStructured": [StructuredAddressProjection];
  "update:deliveryStreetNumber": [string];
  "update:deliveryNeighborhood": [string];
  "update:deliveryComplement": [string];
  "update:deliveryInstructions": [string];
  "update:deliveryDate": [string];
  "update:deliveryTimeSlot": [string];
  "update:deliveryFeeOverrideInput": [string];
  "update:deliveryFeeOverride": [boolean];
  "update:changeForInput": [string];
  "update:orderNotes": [string];
  "update:receiptChannels": [string[]];
  "update:receiptEmail": [string];
  "update:saveReceiptContact": [boolean | null];
  "update:saveReceiptTaxId": [boolean | null];
  "update:confirmReceiptTaxId": [boolean];
  back: [];
  submit: [];
  /** O operador conferiu o Pix da venda mista ("Recebi o Pix"), logo antes do submit. */
  confirmPix: [];
  lookupCustomer: [];
  resolveCustomer: [done: (saved: boolean) => void];
  decisionConfirm: [ownerRef?: string];
  decisionCancel: [];
  decisionMerge: [candidate?: ServerConflictCandidate];
  /** LIBERAR o contato preso num cadastro desativado. */
  decisionRelease: [value: string];
  decisionPick: [ServerConflictCandidate];
  clearCustomer: [];
  search: [string];
  selectResult: [POSCustomerSearchResult];
  applyCustomerFavorite: [];
  repeatCustomerLastOrder: [];
  /** Um padrão do cliente virado no modal: vale nesta venda, na hora. */
  applyPreference: [key: "cpf_na_nota" | "email_receipt", value: boolean];
  pickSavedAddress: [SavedAddressProjection];
  /** Tira o endereço da entrega em edição (o cadastro do cliente não muda). */
  clearAddress: [];
  /** Desfaz o tirar: o endereço volta para a entrega. */
  restoreAddress: [];
}>();

// TOTAL QUE AINDA PODE MUDAR NÃO APARECE COMO TOTAL (regra do dono). Sem a
// revisão do servidor, o herói não mostra número nenhum: nem o último total
// (que já não vale: o desconto mudou), nem a estimativa do carrinho (que não
// sabe o desconto da venda nem a taxa). Riscar o anterior também não serve:
// nesta suíte, número riscado é o preço ANTES do desconto (tela do cliente), e
// o operador leria "ficou mais barato". O que aparece é o estado: calculando,
// ou não calculado com o motivo.
// Nota fiscal é SECUNDÁRIA: mora na coluna "Nota e comprovante" (não é botãozão
// no grid) e só aparece quando a loja ofereceu NFC-e no PDV E o adapter fiscal
// está configurado.
// No saldo da encomenda a nota já foi decidida na venda: a seção não existe.
const supportsFiscalDocument = computed(
  () => !props.balance && !!props.checkoutContract?.capabilities?.supports_fiscal_document,
);
const savedAddresses = computed(() => props.customerLookup?.saved_addresses || []);
// O total da tela é o do servidor ou nenhum: a review da venda, ou o saldo que a
// encomenda já traz apurado (no saldo não há o que revisar).
const totalConfirmed = computed(() => !!props.balance || !!props.review);
const totalDisplay = computed(() => props.balance?.amountDisplay ?? props.review?.total_display ?? "");
const needsReview = computed(() => !totalConfirmed.value);
const approvalBlocking = computed(() => !!props.review?.requires_manager_approval && !props.managerApproved);
// ENCOMENDA ACIMA DO PLANO (D-041, WP-E2): bloqueia e só o gerente libera, vendo
// os dois números. Os números são do servidor (`review.preorder_over_plan`).
const overPlanLines = computed(() =>
  props.review?.approval_reasons?.includes("preorder_over_plan") ? (props.review.preorder_over_plan ?? []) : [],
);
const overPlanText = computed(() => overPlanSummary(overPlanLines.value));
// No AVISO, os outros motivos seguem a copy do diálogo (`managerAuthReason`) e o do
// plano fala pelos números, com a frase própria. O diálogo recebe todos: lá o do
// plano tem nome na descrição e os números no contexto (#2676).
const otherApprovalReasons = computed(() =>
  (props.review?.approval_reasons ?? []).filter((reason) => reason !== "preorder_over_plan"),
);
const managerThresholdQ = computed(() => props.review?.manager_approval_threshold_q || 0);
// O desconto MANUAL (linha + venda) que o teto mede: é o número que o gerente assina.
const manualDiscountQ = computed(() => (props.review?.line_discount_q || 0) + (props.review?.order_discount_q || 0));
// AVISOS DA REVIEW QUE ESTA TELA NÃO CONSEGUE RENOVAR.
//
// A review só é refeita quando muda o CARRINHO (item, desconto, entrega). Mexer
// nas linhas de pagamento, no troco-para ou no numpad NÃO a renova — então todo
// aviso do servidor que fala de PAGAMENTO nasce com data de validade e não tem
// gesto capaz de calá-lo. O sintoma é sempre o mesmo e sempre o pior possível:
// uma frase congelada dizendo que falta dinheiro, dez centímetros acima de um
// "RESTANTE R$ 0,00" vivo e de um Validar verde. O operador aprende a não ler
// nenhuma das duas.
//
// Quem responde por cada um deles AO VIVO já existe nesta tela:
//   · cobertura e troco → a leitura RESTANTE/TROCO e o herói;
//   · excedente sem troco possível → o bloqueio do Validar (abaixo);
//   · combinado da porta menor que o total → a legenda do próprio campo.
// O contrato do servidor fica como está: outros consumidores da review — e o
// commit, que é quem de fato recusa — continuam recebendo os códigos.
const STALE_BY_CONSTRUCTION = new Set([
  "cash_tendered_amount_blank",
  "tender_overpaid_non_cash",
  "payment_tenders_required",
  "payment_tenders_total_mismatch",
  "change_for_below_total",
]);
// Excedente em cartão/Pix é erro de digitação, e não existe troco para desfazê-lo:
// o operador precisa vê-lo NA HORA em que digita. Conta local (`nonCashExcessQ`)
// sobre o `paymentTotalQ` — com a review em trânsito, o total 0 fazia toda linha
// digital virar "excedente" por meio segundo.
const nonCashExcess = computed(() => (props.splitParts?.length ? sumQ(props.splitParts.map((part) => part.excessQ)) : nonCashExcessQ(props.paymentTenders, props.paymentTotalQ)));
// O troco grande que o operador JÁ conferiu, pelo valor: mudar o recebido pede a
// conferência de novo (ver `isImplausibleChange`).
const confirmedBigChangesQ = ref<number[]>([]);
// Agendado sem cliente: o servidor recusa a encomenda anônima
// (`customer_required_for_scheduled`) — o botão trava ANTES, com o motivo.
// A REGRA é a mesma do chip que pulsa na barra do topo, e por isso vem da
// mesma função. O `ref` do cadastro conta: o servidor aceita qualquer um dos
// três identificadores, e o cadastro só-com-CPF (sem telefone) existe.
const scheduledWithoutCustomer = computed(() => scheduledNeedsCustomer({
  deliveryDate: props.deliveryDate,
  deliveryTimeSlot: props.deliveryTimeSlot,
  fulfillmentType: props.fulfillmentType,
  today: props.scheduleToday,
  customerName: props.customerName,
  customerPhone: props.customerPhone,
  customerRef: props.customerLookup?.ref || "",
}));
const reviewWarnings = computed(() => {
  const fromServer = (props.review?.warnings ?? []).filter(
    (w) => !STALE_BY_CONSTRUCTION.has(w.code)
      // AGENDADO SEM CLIENTE não fala duas vezes. Quem vigia a condição AO VIVO é
      // o bloqueio do CTA (`scheduledWithoutCustomer`), e é ele que traz o toque
      // que resolve. O aviso do servidor dizia a MESMA coisa, com mais palavras,
      // sem caminho e — porque a review só é refeita quando o CARRINHO muda —
      // podendo ficar defasado ao lado de um cabeçalho já com o nome do cliente.
      // Dois avisos para uma pendência é o que faz o operador parar de ler os dois.
      && w.code !== "customer_required_for_scheduled"
      // Endereço incompleto para a nota e mínimo de entrega: quem fala é o
      // bloqueio do Validar.
      && w.code !== "delivery_address_incomplete"
      && w.code !== "below_delivery_minimum"
      && w.code !== "delivery_out_of_area"
      // RESSALVA DE ITEM (estoque, cardápio, lote) é terciária: não vira caixa, vira
      // sinal no item e o chip "N ressalvas" (dono, 03/11/2026: "vai virar ruído").
      && !REMARK_CODES.has(w.code),
  );
  return fromServer;
});
// As ressalvas de item: a venda vale, é para conferir depois. Um chip só, com a frase
// no toque, e o ⚠ no item da conta (pelo `sku` que a review manda).
const REMARK_CODES = new Set(["item_low_stock", "item_not_ready"]);
// A linha acima do plano já fala no bloqueio do Validar, com os dois números:
// a ressalva dela não se repete no chip (nada é dito duas vezes na mesma tela).
const remarks = computed(() => {
  const overPlanSkus = new Set(overPlanLines.value.map((line) => line.sku));
  return (props.review?.warnings ?? []).filter(
    (w) => REMARK_CODES.has(w.code) && !(w.code === "item_low_stock" && w.sku && overPlanSkus.has(w.sku)),
  );
});
const remarkBySku = computed(() => {
  const map = new Map<string, string>();
  for (const remark of remarks.value) if (remark.sku) map.set(remark.sku, remark.message);
  return map;
});

// On-demand sale-data drawers (Odoo-style: customer/fulfillment/discount are
// actions that open a sheet, not a wall of fields next to the payment).
const fulfillmentSheetOpen = ref(false);
const customerSheetOpen = ref(false);
function onSelectResult(result: POSCustomerSearchResult) {
  emit("selectResult", result);
}
// Reset the shared search when the customer modal reopens fresh — e devolve o
// foco ao botão que o abriu (diálogo controlado: sem isto o foco morre no body).
// O botão do Cliente existe em DOIS lugares que nunca aparecem juntos (o chip,
// abaixo de `xl`; a coluna de contexto, a partir dele), então o foco não pode
// morar num `ref` fixo: devolvê-lo ao botão escondido é o mesmo que perdê-lo no
// body. Procura-se o que está visível na hora.
function focusCustomerControl() {
  const candidates = Array.from(
    document.querySelectorAll<HTMLButtonElement>('[data-context-entry="customer"]'),
  );
  (candidates.find((el) => el.offsetParent !== null) || candidates[0])?.focus();
}
watch(customerSheetOpen, async (open) => {
  if (open) return;
  emit("search", "");
  if (!import.meta.client) return;
  await nextTick();
  focusCustomerControl();
});
const scheduleSheetOpen = ref(false);
// O resumo do "quando" para o atalho dentro do Recebimento se explicar sozinho.
const scheduleChipLabel = computed(() => scheduleLabel(
  props.deliveryDate,
  resolveWindowLabel(props.deliveryTimeSlot, [props.deliverySlots, props.canonicalDeliverySlots ?? []]),
  props.scheduleToday,
));
const discountSheetOpen = ref(false);
// O CUPOM. O operador digita, a revisão confere pelas regras da loja e devolve
// quanto ele tirou (já no preço das linhas, como a promoção) ou o motivo da recusa.
const couponSheetOpen = ref(false);
const couponDraft = ref("");
const couponApplied = computed(() => Boolean(props.couponCode));
watch(couponSheetOpen, (open) => {
  if (open) couponDraft.value = props.couponCode || couponDraft.value;
});
function submitCoupon() {
  if (!couponDraft.value.trim()) return;
  emit("applyCoupon", couponDraft.value);
}
function removeCouponFromSale() {
  couponDraft.value = "";
  emit("removeCoupon");
}
const splitSheetOpen = ref(false);

// Foco automático no modal de Recebimento: com entrega selecionada, quem recebe
// o foco é a busca de endereço (o campo que o operador veio preencher) — tanto
// na abertura do modal quanto ao alternar retirada→entrega com ele aberto.

// The instrument (right zone): the numpad edits the SELECTED tender, so it lights
// up once a tender exists; cédulas are the cash nuance, offered only when the
// selected tender is cash. BR notes (2/5/10/20/50/100) — the first tap after
// selecting a tender SETS (the customer handed R$50), then accumulates.
const digitKeys = ["1", "2", "3", "4", "5", "6", "7", "8", "9"];
// Cédulas que o cliente entrega — vêm do CONTRATO (cash_tender_delta_presets_q),
// com as notas BR como fallback; cada toque SOMA na linha de dinheiro
// selecionada (o primeiro toque sobre valor automático substitui).
const cashNotesQ = computed(() => contractCashNotesQ(props.checkoutContract));
// Na retirada não se conta nota nenhuma agora: as cédulas são de quem recebe já.
const cashSelected = computed(() => props.selectedTenderMethod === "cash" && props.paymentCollection !== "on_delivery");
/** O rótulo do total: o que se cobra agora, ou o que se recebe na retirada/entrega. */
const totalLabel = computed(() => {
  if (props.balance) return "A receber";
  if (props.paymentCollection !== "on_delivery") return "Total a cobrar";
  return props.fulfillmentType === "delivery" ? "A receber na entrega" : "A receber na retirada";
});

// De onde a taxa saiu, em português de balcão. Quem cobra é a loja; a frase
// existe para o operador saber DIZER isso ao cliente, em vez de repetir um
// número que ele não sabe justificar.
// "Sem janela neste dia" é um FATO; "ainda não sei" é outra coisa. Dizer o
// primeiro enquanto a resposta não chegou fazia a tela mentir para o operador
// justo no formulário que ele acabara de abrir.
// O CPF de volta na tela, formatado e por INTEIRO. Mostrar só o rabo do número
// não responde a pergunta que o cliente faz — ele quer saber se o documento DELE
// entrou. Quem digitou está com o cliente na frente; esconder metade não protege
// ninguém e deixa os dois no escuro.
// O documento se lê pontuado enquanto se digita — é assim que a pessoa CONFERE
// o próprio CPF, em blocos de três. Cru, "52998224725" obriga a contar dígito a
// dígito, e ninguém confere o que não consegue ler.
// O teclado só vale quando há uma linha de pagamento selecionada para editar.
const numpadActive = computed(() => props.selectedTenderIndex >= 0 && props.selectedTenderIndex < props.paymentTenders.length);

// A MÁSCARA E O VALOR GUARDADO precisam parar no mesmo dígito. A máscara fazia
// `slice(0, 14)` e o que era emitido não: digitando um 15º dígito a tela seguia
// exibindo um CNPJ completo enquanto o valor guardado tinha 15 — e o eco logo
// abaixo dizia "Documento incompleto" sobre um número que parecia perfeito.
// Guardamos só dígitos (é o que o intent envia de qualquer jeito) e cortamos na
// origem.
const invoiceTaxIdMasked = computed(() => maskTaxId(props.invoiceTaxId));

// "Sai na nota" é uma PROMESSA, e promessa se confere. Onze dígitos quaisquer
// viravam um check verde: o operador lia de volta com confiança, o cliente
// confirmava, e a rejeição da NFC-e chegava com ele já na rua. Contar dígito não
// é conferir documento — quem confere é o dígito verificador.
const taxIdEcho = computed(() => taxIdEchoFor(props.invoiceTaxId));

// "Do cadastro" só se o valor ainda É o do cadastro: assim que o operador troca,
// o aviso some, porque aí não é mais o documento do cliente que está ali.
const digitsOf = (value: string) => value.replace(/\D/g, "");
const taxIdIsFromCadastro = computed(
  () => !!props.customerLookup?.tax_id && digitsOf(props.invoiceTaxId) === digitsOf(props.customerLookup.tax_id),
);
const emailIsFromCadastro = computed(
  () => !!props.customerEmail.trim() && props.receiptEmail.trim().toLowerCase() === props.customerEmail.trim().toLowerCase(),
);

// A OFERTA de guardar o contato do comprovante no cadastro. O cadastro do
// lookup é a régua: falta o campo (oferece salvar), é igual (nada a dizer),
// diverge (oferece ATUALIZAR, desmarcado) — e sem cliente identificado a oferta
// é "Salvar como cliente?", já marcada.
const offerCustomer = computed(() =>
  props.customerLookup
    ? {
        name: props.customerLookup.name,
        email: props.customerLookup.email,
        tax_id: props.customerLookup.tax_id,
      }
    : null,
);
// A MESMA regra que o builder do intent lê: se a tela perguntar sobre um
// endereço e o payload levar outro, a confirmação vira mentira.
const receiptOffers = computed(() =>
  receiptSaveOffers({
    customerRef: props.customerRef,
    receiptEmail: props.receiptEmail,
    customerEmail: props.customerEmail,
    invoiceTaxId: props.invoiceTaxId,
    wantsCpfOnInvoice: props.wantsCpfOnInvoice,
    customerTaxId: props.customerTaxId,
    customer: offerCustomer.value,
  }),
);
const receiptEmailOffer = computed(() => receiptOffers.value.email);
const receiptTaxIdOffer = computed(() => receiptOffers.value.taxId);
const saveReceiptEmailChecked = computed(() =>
  receiptContactChecked(receiptEmailOffer.value, props.saveReceiptContact),
);
// A segunda metade da promessa: quem chega ao fechamento pelo teclado nunca viu
// o popover, e ninguém deve descobrir depois que um cadastro mudou.
// ⚠️ ARMADO, não marcado. O CPF divergente só entra no resumo depois da
// segunda palavra: anunciar "a identidade fiscal vai mudar" sobre uma ordem que
// o intent NÃO vai mandar seria a confirmação virando mentira ao contrário.
const receiptSaveLines = computed(() =>
  receiptSaveSummary([
    { offer: receiptEmailOffer.value, checked: saveReceiptEmailChecked.value },
    {
      offer: receiptTaxIdOffer.value,
      checked: receiptContactArmed(
        receiptTaxIdOffer.value, props.saveReceiptTaxId, Boolean(props.confirmReceiptTaxId),
      ),
    },
  ]),
);

// Os canais do comprovante são uma LISTA no contrato; na tela são dois switches.
// Um estado, duas leituras — nada de segundo lugar guardando a mesma verdade.
const wantsEmailReceipt = computed(() => props.receiptChannels.includes("email"));
const wantsPrintedReceipt = computed(() => props.receiptChannels.includes("print"));
function setReceiptChannel(ref: string, on: boolean) {
  const next = on
    ? (props.receiptChannels.includes(ref) ? props.receiptChannels : [...props.receiptChannels, ref])
    : props.receiptChannels.filter((c) => c !== ref);
  emit("update:receiptChannels", next);
}

/** O troco a entregar agora: na conta dividida, só o de quem está na frente, nunca a soma (`splitChange`). */
const splitNow = computed(() => splitChange(props.splitParts ?? [], props.paymentTenders));
const changeToGiveQ = computed(() => (props.splitParts?.length ? splitNow.value?.nowQ ?? 0 : props.paymentChangeQ));
const changeTitle = computed(() => (splitNow.value ? `Troco · ${splitNow.value.who}` : "Troco"));
// The adaptive live readout under the hero — one line that carries the state the
// operator needs right now, so the big number stays the (stable) sale total.
const payState = computed<"pending" | "idle" | "short" | "change" | "ready">(() => {
  // Troco, restante e "coberto" são contas sobre o total: sem ele, nenhum vale.
  if (!totalConfirmed.value) return "pending";
  // Na retirada (ou na entrega) nada é recebido agora: não há troco nesta tela.
  // O troco de quem leva mora no "Troco para quanto?" (beta test de 05/11/2026:
  // "TROCO R$ 23,00" numa encomenda que só se paga na retirada).
  if (changeToGiveQ.value > 0) return props.paymentCollection === "on_delivery" ? "ready" : "change";
  if (props.paymentCovered) return "ready";
  if (props.paymentTenders.length) return "short";
  return "idle";
});

const discountValueNum = computed(
  () => Number(String(props.discountValue).replace(",", ".").replace(/[^0-9.]/g, "")) || 0,
);
const hasDiscount = computed(() => discountValueNum.value > 0);
// A ETIQUETA DO BOTÃO diz o que vai ser tirado, não o que foi digitado.
// `R$ ${discountValue}` cru devolvia "R$ 5.5" (ponto, sem centavos) para quem
// digitou 5,5 — e, pior, "R$ 50" numa venda de R$ 20, enquanto o servidor
// aplica `min(subtotal, pedido)` e o resumo à direita (que só existe a partir
// de `lg`) mostrava R$ 20,00. Abaixo de 1280px o operador só via o errado.
const discountSummary = computed(() => {
  if (props.discountType !== "fixed") return `${discountValueNum.value}%`;
  const asked = moneyInputToQ(props.discountValue);
  const cap = props.review?.subtotal_q ?? asked;
  return formatBRL(Math.min(asked, cap));
});

// ── AJUSTES DA CONTA: "ativado" e "em uso" são estados DIFERENTES ───────────
//
// O par desconto/divisão age sobre o VALOR, e o operador precisa ler de relance
// se está agindo — um botão que não muda de cara quando está ligado obriga a
// abrir o modal só para conferir, com o cliente na frente.
//
// São dois estados, e o botão mostra os dois: ARMADO (a divisão existe, nada
// lançado ainda) e EM USO (já tem parte paga). A distinção não é preciosismo:
// desarmar uma divisão armada é gratuito, desarmar uma em uso mexe em linhas de
// pagamento que já estão na tela.
const splitActive = computed(() => props.splitCount > 0);
const splitInProgress = computed(() => splitActive.value && props.splitPaidCount > 0);
/** "3" enquanto armado; "1/3" a partir da primeira parte lançada. */
const splitBadge = computed(() => (
  splitInProgress.value ? `${props.splitPaidCount}/${props.splitCount}` : String(props.splitCount)
));
/** Quanto ficaria cada parte se a conta fosse dividida em `n`: uma por pessoa, quando alguém já lançou. */
function splitShareLabel(n: number): string {
  if (!totalConfirmed.value) return "calculando";
  const owed = divideInto(n, props.paymentTenders, props.paymentTotalQ)?.owed;
  if (!owed) return "já pagaram";
  return Math.max(...owed) - Math.min(...owed) <= 1 /* só os centavos diferem */ ? `${formatBRL(owed[0]!)} cada` : owed.map((owedQ) => formatBRL(owedQ)).join(" · ");
}

// O RESUMO DO PEDIDO — o que está sendo cobrado. No checkout o operador via só
// o total: um número sem os itens que o compõem, justo na hora em que o cliente
// pergunta "por que deu isso?". Vem do mesmo carrinho da tela de venda; a tela
// mostra, não recalcula.
const summaryLines = computed(() =>
  props.items.map((item) => ({
    // A CHAVE é a linha, não o produto: duas linhas do mesmo item na comanda
    // (uma já na cozinha, outra nova) davam `:key` repetido, e o Vue passava a
    // reaproveitar o nó errado ao reordenar o resumo.
    lineId: item.line_id,
    name: item.name,
    /** A ressalva do item (estoque, cardápio, lote), se a review mandou uma. */
    remark: remarkBySku.value.get(item.sku) || "",
    /** Já está na cozinha (o ícone cheio) ou vai ao finalizar (vazado). */
    fired: Boolean(item.fired),
    qty: item.qty,
    qtyLabel: lineQtyLabel(item),
    totalDisplay: formatBRL(lineTotalQ(item)),
    /** A etiqueta riscada, quando o que se cobra é menor. "" quando não há. */
    listDisplay: lineListTotalDisplay(item),
    /** POR QUE está mais barato — o desconto que venceu a linha. */
    discountLabel: lineDiscountBadge(item, props.discountReasons),
  })),
);
// A review separou os dois escopos do desconto? Um payload antigo (em voo no
// meio de um deploy) traz só o total, e aí o bloco volta a mostrar uma linha só.
const discountByScope = computed(
  () => !!props.review && (props.review.line_discount_q > 0 || props.review.order_discount_q > 0),
);
const summaryUnits = computed(() => props.items.reduce((sum, item) => sum + lineUnits(item), 0));

// Kitchen clarity: tell the operator, unequivocally, what finalizing will do
// vs what was already fired — so it's never a mystery whether food was sent.
/** Unidades que a cozinha já tem em mãos — acende o destaque da frase. */
const firedUnits = computed(() => firedKitchenQty(props.items));
/** Unidades que o fogão está fazendo e a conta não cobra — ver `kitchenSurplusQty`. */
const kitchenSurplus = computed(() => props.items.reduce((total, item) => total + kitchenSurplusQty(item), 0));
// A frase é presentation PURA (`kitchenHandoffNote`): ela conta unidades, como o
// botão de enviar, e não linhas — "1 item já está na cozinha" com três chás numa
// linha só era o número errado no lugar onde o operador confere o que já saiu.
// Encomenda para OUTRO dia: a cozinha só a recebe na data combinada. As duas
// datas são ISO (AAAA-MM-DD) e o "hoje" é o da loja, vindo do servidor.
const kitchenDeferred = computed(() =>
  Boolean(props.scheduleToday) && (props.deliveryDateEffective || "") > props.scheduleToday,
);
// Encomenda cobrada por Pix ou link: vai à cozinha quando o dinheiro entrar
// (política da casa: encomenda cobra antes; `lifecycle._on_paid`).
const tenderMethods = computed(() => props.paymentTenders.map((tender) => tender.method));
const kitchenWaitsPayment = computed(() =>
  props.salesMode === "order"
  && chargeWaitsForProvider({ collection: props.paymentCollection, methods: tenderMethods.value }),
);
const kitchenNote = computed(() =>
  kitchenHandoffNote(props.items, {
    deferred: kitchenDeferred.value,
    waitsPayment: kitchenWaitsPayment.value,
    goesToKitchen: props.kitchenStations ? (item) => Boolean(props.kitchenStations?.[item.sku]) : undefined,
  }),
);

// Payment by injection: methods become "add a tender" buttons; the operator
// covers the total in any combination of forms. No "mixed" selection.
// Os BOTÕES respeitam o modo da venda (o link só aparece em Encomendas); as
// LINHAS já lançadas leem a lista inteira, para nenhuma perder o rótulo.
const injectableMethods = computed(() =>
  toInjectableMethods(props.paymentMethods, {
    houseAccount: Boolean(props.customerLookup?.house_account),
    salesMode: props.salesMode,
  }),
);
const labelledMethods = computed(() =>
  toInjectableMethods(props.paymentMethods, { houseAccount: Boolean(props.customerLookup?.house_account) }),
);
// D/P/C — a tecla de cada forma, derivada do rótulo do contrato. Escolher a
// forma é o gesto de TODA venda; era o único do checkout que exigia o mouse.
const methodKeys = computed(() => methodShortcuts(injectableMethods.value));
const tenderLines = computed(() => props.paymentTenders.map((tender) => tenderLineView(tender, labelledMethods.value)));
// Na conta dividida cada linha diz de quem é, a parte e o troco. Quem ainda deve entra embaixo, com o que falta.
const lineOwner = computed(() => ownerByLine(props.splitParts ?? [], props.paymentTenders));
// Encomenda de outro dia não oferece "Na retirada" (D-041): é a mesma régua da
// cozinha que espera a data (`kitchenDeferred`).
const deliveryCollections = computed(() => collectionsForFulfillment(
  props.paymentCollections,
  props.fulfillmentType,
  props.salesMode,
  kitchenDeferred.value,
));
const paymentGuidance = computed(() => orderPaymentGuidance({
  salesMode: props.salesMode,
  fulfillmentType: props.fulfillmentType,
  collection: props.paymentCollection,
  methods: props.paymentTenders.map((tender) => tender.method),
}));

// ── O LINK COBRA A VENDA INTEIRA ─────────────────────────────────────────
//
// Ele é a única forma do balcão que depende de uma cobrança REMOTA, e ela só é
// criada quando a venda é dele sozinho (`payment.initiate`). Em venda MISTA o
// servidor liquidaria o link como se o dinheiro já tivesse entrado, sem gerar
// URL nenhuma — venda paga, cliente sem link, dinheiro que nunca chega.
//
// A tela impede antes, e SEM apagar o que o operador já digitou: quem estiver
// lançado desabilita o outro lado. O servidor recusa de todo jeito
// (`link_requires_full_payment`); isto aqui é a gêmea, não a trava.
// A CONFERÊNCIA DA MAQUININHA. Crédito e débito não passam por gateway: o
// cartão é passado no terminal físico e o valor é DIGITADO à mão. Errar um
// dígito ali é cobrar do cliente um valor que a venda não conhece — e o sistema
// só descobre no fechamento do dia, quando a adquirente não bate com o livro.
// Um passo visual antes de fechar é o que separa "o operador leu o valor" de
// "o operador lembrou o valor".
//
// ⚠️ Sai de cena inteiro quando o TEF da Stone entrar: ali o terminal recebe o
// valor pela API e não há o que conferir. Ver docs/plans/completed/WP-PAGAMENTO-LINK-E-TEF.md.
const machineTenders = computed(() => machineTenderLines(tenderLines.value));
// O Pix da venda MISTA entra no mesmo degrau (P1-7): sem provedor, quem atesta
// que o dinheiro entrou é o operador, com o gesto "Recebi o Pix".
const pixTenders = computed(() => attestedPixLines(tenderLines.value));
const confirmTenders = computed(() => [...machineTenders.value, ...pixTenders.value]);
const confirmView = computed(() =>
  paymentConfirmView({ machine: machineTenders.value.length, pix: pixTenders.value.length }),
);
const machineConfirmOpen = ref(false);

const hasLinkTender = computed(() => props.paymentTenders.some((tender) => tender.method === "link"));
const hasNonLinkTender = computed(() => props.paymentTenders.some((tender) => tender.method !== "link"));
const pixProviderTest = computed(() => pixProviderTestConstraint(props.paymentConstraints));
const hasPixProviderTestTender = computed(() =>
  !!pixProviderTest.value && props.paymentTenders.some((tender) => tender.method === "pix"),
);
const hasNonPixTender = computed(() => props.paymentTenders.some((tender) => tender.method !== "pix"));
const pixProviderTestExceeded = computed(() =>
  hasPixProviderTestTender.value && exceedsPaymentConstraint(props.paymentTotalQ, pixProviderTest.value),
);
const pixProviderTestMixed = computed(() =>
  hasPixProviderTestTender.value && (splitActive.value || hasNonPixTender.value),
);
const pixProviderTestLimitDisplay = computed(() => pixProviderTest.value?.max_amount_display || "R$ 10,00");
const pixProviderTestMessage = computed(() => pixProviderTest.value?.message || (
  `Ambiente de testes: a Efí simula a confirmação de Pix de até ${pixProviderTestLimitDisplay.value}. `
  + "Para continuar, troque a forma de pagamento ou ajuste os itens do pedido."
));
// Dentro do limite o aviso só informa: a frase do contrato manda trocar a forma,
// e isso ao lado de "está dentro do limite" obriga o operador a escolher uma leitura.
const pixProviderTestWithinLimitMessage = computed(() =>
  `Ambiente de testes: a Efí simula a confirmação de Pix de até ${pixProviderTestLimitDisplay.value}.`,
);
/** Dá para dividir a conta AGORA? O link cobra a venda inteira, então ele fecha
 *  a porta — a não ser que a divisão já esteja armada, e aí o modal é por onde
 *  se desfaz. UMA verdade só: o botão e a tecla F10 leem daqui, senão o teclado
 *  abriria um modal que o dedo não consegue abrir. */
const splitAvailable = computed(() =>
  !(hasLinkTender.value && !splitActive.value) && !hasPixProviderTestTender.value,
);
// No modal de dividir, o NÚMERO do botão é a própria tecla. Escolher o número já
// é a decisão inteira, então a tecla escolhe E fecha, como o toque. Não disputa
// com ninguém: o diálogo prende o foco em si e o shell cala os atalhos globais
// enquanto ele está aberto (`globalKeysBlocked`) — "2" só tem este dono aqui.
// "1" desfaz (uma pessoa = não dividir), e só quando há divisão a desfazer,
// como o botão. As mesmas recusas do dedo: com link lançado os presets não
// respondem, porque os botões também não.
function splitCountFromKey(key: string): number | null {
  if (key === "1") return 0;
  const n = Number(key);
  return SPLIT_PRESETS.includes(n) ? n : null;
}
function onSplitKeydown(event: KeyboardEvent) {
  if (event.altKey || event.ctrlKey || event.metaKey || event.repeat) return;
  const n = splitCountFromKey(event.key);
  if (n === null) return;
  if (n === 0 ? !splitActive.value : hasLinkTender.value || hasPixProviderTestTender.value) return;
  // A tecla é DESTE diálogo e morre aqui. Fechar o modal desmonta o diálogo
  // antes de o evento chegar ao `window`, e o atalho global de pagamento
  // (`globalKeysBlocked` consulta o DOM, que já não tem o diálogo) mandava o
  // mesmo "2" para o valor da forma selecionada: Débito de R$ 12,00 virava
  // R$ 2,00 (beta test de 05/11/2026).
  event.preventDefault();
  event.stopPropagation();
  event.stopImmediatePropagation();
  emit("setSplitCount", n);
  splitSheetOpen.value = false;
}
/** Este método está indisponível AGORA por causa da exclusividade do link? */
function blockedByLink(ref: string): boolean {
  return ref === "link" ? hasNonLinkTender.value : hasLinkTender.value;
}

function blockedByPixProviderTest(ref: string): boolean {
  if (!pixProviderTest.value) return false;
  if (ref === "pix") return splitActive.value || hasNonPixTender.value;
  return hasPixProviderTestTender.value;
}

const onDelivery = computed(
  () => props.paymentCollection === "on_delivery",
);
function blockedForDelivery(method: string): boolean {
  return onDelivery.value && !["cash", "credit", "debit"].includes(method);
}

// A forma de pagamento espera a revisão, como o "Validar". Abrir o checkout ou
// mexer no desconto zera a revisão antes de o servidor responder; nessa janela o
// total é o interino (a última revisão vencida, ou o líquido do carrinho), e o
// primeiro lançamento nasceria dimensionado por ele. Quando a revisão volta com
// o desconto, ninguém redimensiona o que já foi escolhido. A trava é aqui, na
// porta de entrada do valor; a conta do total interino fica como está.
function awaitingReviewReason(): string | undefined {
  if (!needsReview.value) return undefined;
  return props.reviewFailed
    ? "O total não foi calculado. Toque em Tentar de novo."
    : "Calculando o total. A forma libera assim que ele chegar.";
}

function paymentMethodBlockedReason(ref: string): string | undefined {
  const awaiting = awaitingReviewReason();
  if (awaiting) return awaiting;
  // No saldo da encomenda, o servidor diz quando o Pix não cobra (parte já paga,
  // teto do Pix de testes): a forma fica apagada com a frase dele.
  if (props.balance && ref === "pix" && props.balance.pixBlockedReason) return props.balance.pixBlockedReason;
  if (blockedForDelivery(ref)) {
    const handoff = props.fulfillmentType === "pickup" ? "retirada" : "entrega";
    return `Pix Efí e pagamentos online precisam da confirmação automática antes da ${handoff}. Escolha o recebimento antecipado.`;
  }
  if (blockedByLink(ref)) return "O link de pagamento cobra a venda inteira";
  if (blockedByPixProviderTest(ref)) {
    return "Durante os testes da Efí, Pix não pode ser combinado ou dividido. Remova o Pix para trocar a forma.";
  }
  return undefined;
}

// Validar (Odoo's Validate): NO "pay it all" shortcut — the button stays disabled
// until a payment form is consciously chosen and covers the total. This prevents
// the impulse to finalize a sale without paying attention to the method.
// Validar: enabled once a form covers the total. When the review demands manager
// approval and it isn't given yet, the click opens the authorization dialog
// (instead of disabling the button with a cramped inline field).
const needsAuth = computed(() => approvalBlocking.value);
const managerAuthOpen = ref(false);
// O MOTIVO DA LIBERAÇÃO ACIMA DO PLANO (#3688): uma linha opcional no mesmo
// diálogo, sem passo novo. Viaja com a conferência do gerente e entra no carimbo;
// o pedido o guarda em `preorder_over_plan.note` e o Gestor o lê na "Promessa em
// risco". Começa vazio a cada abertura: o motivo é desta liberação.
const overPlanNote = ref("");
// Servidor recusou o PIN → reabre o diálogo com a mensagem (o dialog limpa o PIN
// no seu próprio watch de `error`). Sem isto, o operador fica sem caminho.
watch(() => props.managerApprovalError, (message) => {
  if (message) managerAuthOpen.value = true;
});
const ctaLabel = computed(() => {
  // A revisão falhou: o botão deixa de fingir que está carregando e vira a
  // própria saída. Girar para sempre é a tela mentindo sobre o que está fazendo.
  if (props.reviewFailed) return "Tentar de novo";
  if (needsReview.value) return "Calculando o total…";
  // ⚠️ Este botão NÃO autoriza nem valida: ele abre o teclado do gerente
  // (`onCta` → `managerAuthOpen = true`). Quem conclui é o gerente digitando o
  // PIN, que é, corretamente, o último passo — e só o último passo diz o verbo
  // do ato. Dizia "Autorizar e validar" e entregava uma terceira coisa.
  if (needsAuth.value) return "Pedir autorização";
  // No saldo da encomenda o botão diz o gesto inteiro: receber e entregar.
  return props.balance ? "Receber e entregar" : "Validar";
});
// O QUE SEGURA O BOTÃO — na ordem em que o operador resolve, em três partes:
// a frase (curta, é o que ele lê de longe), o porquê (miúdo, é o que ele DIZ ao
// cliente) e o caminho (um toque, quando esta tela sabe abrir a porta).
// Motivo sem caminho é beco sem saída; motivo comprido não é lido. As duas
// coisas custavam a mesma venda.
// O horário escolhido virou impossível sem ninguém tocar nele. Mesmo helper que
// pinta o chip do topo de vermelho — a tela não pode ter duas opiniões sobre a
// mesma janela.
const scheduleConflictReason = computed(
  () => selectedWindowConflict(props.deliverySlots, props.deliveryTimeSlot),
);
// Levar o foco ao campo que resolve — pelo mecanismo de próximo foco do kit
// (`reveal`: espera o DOM assentar, rola a coluna de trabalho até o campo e
// foca). Sem fonte de fluxo de propósito: nesta tela o foco de teclado é todo
// explícito (o shell captura dígitos e letras fora de input), então só o
// `reveal` entra. Por `aria-label` porque é o nome que o campo já carrega para
// quem não enxerga — um `ref` a mais seria um segundo nome para a mesma coisa,
// e o primeiro a envelhecer.
const { reveal } = useNextFocus();
function focusByAriaLabel(label: string) {
  reveal(() => document.querySelector<HTMLInputElement>(`[aria-label="${label}"]`), { align: "center" });
}

type CheckoutAction = { label: string; run: () => void };
function removePixAndFocusAlternative() {
  const pixIndexes = props.paymentTenders
    .map((tender, index) => tender.method === "pix" ? index : -1)
    .filter((index) => index >= 0)
    .reverse();
  pixIndexes.forEach((index) => emit("removeTender", index));
  reveal(
    () => document.querySelector<HTMLElement>('[data-payment-method]:not([data-payment-method="pix"]):not(:disabled)'),
    { align: "center" },
  );
}

function returnToCart() {
  emit("back");
}

/** O saldo em Pix: tira as outras linhas e a divisão, e o Pix assume o valor inteiro. */
// TODA RECUSA DO COMMIT TEM QUE TER GÊMEA AQUI. O servidor recusa a venda em
// sete portões; a tela apresenta a mesma recusa e o caminho para resolvê-la.
//
// A ordem é a da conversa do balcão: quem é o cliente, o que foi prometido, o
// que sai na nota, e só então o dinheiro.
const ctaBlock = computed<{
  message: string;
  hint?: string;
  action?: CheckoutAction;
  actions?: CheckoutAction[];
} | null>(() => {
  if (!props.balance && !props.items.length) {
    return {
      message: "Comanda vazia.",
      hint: "Não há o que cobrar.",
      action: { label: "Voltar à comanda", run: () => { emit("back"); } },
    };
  }
  if (props.saleBlockedReason) {
    return {
      message: props.saleBlockedReason,
      hint: "Esta loja não vende sem conexão. Os itens ficam na comanda até a rede voltar.",
    };
  }
  if (props.reviewFailed) {
    return {
      message: "O total não foi calculado.",
      hint: props.reviewFailureReason || "Confira a conexão e tente de novo.",
    };
  }
  if (props.loading || needsReview.value) return null;
  if (props.paymentTenders.some((t) => blockedForDelivery(t.method))) {
    return {
      message: "Esta forma exige pagamento antecipado.",
      // ⚠️ NÃO cite o rótulo do seletor aqui: no modo encomenda — que é onde
      // este aviso aparece — ele se chama "No balcão", e a frase mandava
      // procurar um "Receber no caixa" que não existe na tela. Descreve-se o
      // efeito, que vale nos dois modos.
      hint: "Troque a linha por dinheiro ou cartão na maquininha, ou cobre agora, antes de o pedido sair.",
    };
  }
  // A Efí de homologação não confirma valores maiores nem Pix misto. Vem cedo
  // porque é uma limitação do instrumento já escolhido, independente dos
  // demais dados do pedido — o aviso precisa estar presente enquanto o Pix está.
  if (pixProviderTestMixed.value) {
    // "Ajustar itens" não desfaz a combinação, então não é saída aqui. Pix
    // sozinho só é saída quando o total cabe no teto.
    const pixAloneFits = !exceedsPaymentConstraint(props.paymentTotalQ, pixProviderTest.value);
    const pixAlone = splitActive.value
      ? "Desfaça a divisão para usar Pix sozinho no total"
      : "Use Pix sozinho no total";
    return {
      message: "Pix não pode ser combinado nem dividido durante os testes da Efí.",
      hint: pixAloneFits
        ? `${pixAlone}, ou remova o Pix e escolha outra forma.`
        : "Remova o Pix e escolha outra forma.",
      actions: [
        { label: "Trocar forma de pagamento", run: removePixAndFocusAlternative },
      ],
    };
  }
  if (pixProviderTestExceeded.value) {
    return {
      message: pixProviderTestMessage.value,
      actions: [
        { label: "Trocar forma de pagamento", run: removePixAndFocusAlternative },
        { label: "Ajustar itens", run: returnToCart },
      ],
    };
  }
  if (props.salesMode !== "counter" && !props.fulfillmentConfirmed) {
    return {
      message: "Como o cliente vai receber?",
      hint: "Escolher data ou cliente não define entrega ou retirada.",
      action: { label: "Escolher entrega ou retirada", run: () => { fulfillmentSheetOpen.value = true; } },
    };
  }
  if (scheduledWithoutCustomer.value) {
    return {
      message: "Encomenda precisa de cliente.",
      hint: "Identifique quem vai receber a entrega ou retirar o pedido combinado.",
      action: { label: "Identificar cliente", run: () => { customerSheetOpen.value = true; } },
    };
  }
  // O horário virou impossível SOZINHO (o operador combinou 09:00 e só depois
  // lançou a baguete). O chip do topo já ficava vermelho; o Validar seguia
  // verde, e a recusa (`_validate_schedule`) sobe como 422 sem campo nenhum.
  if (scheduleConflictReason.value) {
    return {
      message: "O horário combinado não cabe mais.",
      hint: scheduleConflictReason.value,
      action: { label: "Escolher horário", run: () => { scheduleSheetOpen.value = true; } },
    };
  }
  // Endereço sem as partes que a nota exige (rua, número, bairro, cidade,
  // estado, CEP): a review diz o que falta; aqui ela trava, como o fechamento.
  const addressGap = props.review?.warnings?.find((w) => w.code === "delivery_address_incomplete");
  if (props.fulfillmentType === "delivery" && addressGap) {
    return {
      message: addressGap.message,
      hint: "A nota fiscal da entrega sai com o endereço completo.",
      action: { label: "Completar endereço", run: () => { fulfillmentSheetOpen.value = true; } },
    };
  }
  // `below_delivery_minimum`: a gêmea do `DeliveryZoneRule`. A frase é a do
  // commit, vinda na review; antes dela a recusa só chegava ao Validar — como
  // 500, que o PDV lia como "cobrança não confirmada".
  const belowMinimum = props.review?.warnings?.find((w) => w.code === "below_delivery_minimum");
  if (props.fulfillmentType === "delivery" && belowMinimum) {
    return {
      message: belowMinimum.message,
      hint: "Acrescente itens até o mínimo, ou troque a entrega por retirada.",
      actions: [
        { label: "Acrescentar itens", run: returnToCart },
        { label: "Trocar para retirada", run: () => { fulfillmentSheetOpen.value = true; } },
      ],
    };
  }
  // `delivery_out_of_area`: fora da área, a entrega só fecha com a taxa
  // combinada à mão (o pedido guarda quem combinou). A mesma regra do
  // fechamento, dita aqui com as duas saídas.
  const outOfArea = props.review?.warnings?.find((w) => w.code === "delivery_out_of_area");
  if (props.fulfillmentType === "delivery" && outOfArea && !props.deliveryFeeOverride) {
    return {
      message: outOfArea.message,
      hint: "Para entregar, combine a taxa com o cliente. Ou troque para retirada.",
      actions: [
        {
          label: "Combinar taxa",
          run: () => {
            emit("update:deliveryFeeOverride", true);
            fulfillmentSheetOpen.value = true;
          },
        },
        { label: "Trocar para retirada", run: () => { fulfillmentSheetOpen.value = true; } },
      ],
    };
  }
  // `receipt_email_required`: o canal ligado sem endereço nenhum. O composable
  // cobre o caso comum (cai no e-mail do cadastro); quando os dois estão vazios,
  // a recusa vinha no Validar.
  if (wantsEmailReceipt.value && !props.receiptEmail.trim() && !props.customerEmail.trim()) {
    return {
      message: "Falta o e-mail do comprovante.",
      action: { label: "Preencher", run: () => { focusByAriaLabel("E-mail que recebe a nota"); } },
    };
  }
  if (!props.paymentTenders.length) {
    return {
      message: onDelivery.value
        ? `Escolha como o cliente vai pagar na ${props.fulfillmentType === "delivery" ? "entrega" : "retirada"}.`
        : "Escolha a forma de pagamento.",
    };
  }
  // `preorder_fired_unpaid` — a gêmea. Encomenda que já está na cozinha não
  // valida com Pix ou link pendentes (encomenda cobra antes).
  if (firedPreorderBlocksPendingCharge({
    salesMode: props.salesMode,
    anyFired: props.items.some((item) => item.fired),
    collection: props.paymentCollection,
    methods: tenderMethods.value,
  })) {
    return {
      message: "Esta encomenda já está na cozinha.",
      hint: "Pix e link ficam pendentes até o cliente pagar. Receba em dinheiro ou cartão na maquininha.",
    };
  }
  // `link_requires_full_payment` — a gêmea. Ver `hasLinkTender` acima.
  if (hasLinkTender.value && hasNonLinkTender.value) {
    return {
      message: "O link cobra a venda inteira.",
      hint: "Remova as outras formas, ou troque o link por uma delas.",
    };
  }
  // `link_requires_order_mode` — a gêmea do botão que some no Balcão: uma linha
  // de link que sobrou de Encomendas não chega ao Validar para ser recusada.
  if (hasLinkTender.value && props.salesMode === "counter") {
    return {
      message: "O link de pagamento é só para encomenda.",
      hint: "No balcão, receba em Pix, cartão ou dinheiro.",
    };
  }
  // `link_requires_customer_contact` — o link é uma URL que alguém precisa
  // RECEBER. Sem telefone nem e-mail, a venda fecha aguardando um pagamento que
  // ninguém vai pedir, e a URL só volta pelo gestor.
  if (hasLinkTender.value && !props.customerPhone.trim() && !props.customerEmail.trim()) {
    return {
      message: "O link precisa de um contato.",
      hint: "Telefone ou e-mail: é por onde o link chega ao cliente.",
      action: { label: "Identificar cliente", run: () => { customerSheetOpen.value = true; } },
    };
  }
  // Excedente em cartão/Pix não tem troco que o desfaça: é digitação errada, e
  // o servidor grava o valor inflado como recebido. Era um aviso amarelo ao lado
  // de "Restante R$ 0,00" e de um Validar verde — três estados discordando.
  if (nonCashExcess.value > 0) {
    return {
      message: `Cartão ou Pix ${formatBRL(nonCashExcess.value)} acima ${splitActive.value ? "da parte" : "do total"}.`,
      hint: "Não há troco para forma digital; ajuste a linha.",
    };
  }
  // Dividida, a conferência é do troco de cada pessoa e vem na hora dela, antes de o dinheiro sair.
  const changesQ = props.splitParts?.length ? props.splitParts.map((part) => part.changeQ) : props.paymentCovered ? [props.paymentChangeQ] : [];
  const bigChangeQ = changesQ.find((changeQ) => isImplausibleChange(changeQ) && !confirmedBigChangesQ.value.includes(changeQ));
  if (bigChangeQ) {
    return {
      message: `Troco de ${formatBRL(bigChangeQ)}.`,
      hint: "Confira o valor recebido: troco desse tamanho costuma ser um zero a mais.",
      action: { label: "O troco está certo", run: () => { confirmedBigChangesQ.value.push(bigChangeQ); } },
    };
  }
  if (!props.paymentCovered) {
    const missing = `Faltam ${formatBRL(Math.max(0, props.paymentRemainingQ))} para validar.`;
    return props.splitNote ? { message: `${props.splitNote}.`, hint: missing } : { message: missing };
  }
  return null;
});
// ── A FAIXA DE AVISOS ────────────────────────────────────────────────────────
// UMA faixa, no topo da coluna do valor, com tudo o que a tela tem a dizer — e
// dentro dela uma hierarquia, na ordem em que o operador resolve:
//
//   1. o que TRAVA o Validar, em corpo de leitura e com o toque que resolve;
//   2. o que finalizar VAI fazer (a cozinha, a bobina, o troco do entregador);
//   3. o que a review RESSALVA e não impede.
//
// Ela ficou aqui, e não numa barra no rodapé, porque uma barra atravessando a
// tela para carregar uma frase e dois botões corta o desenho justamente embaixo
// do valor — e rouba a largura das três colunas para isso.
//
// Nada é dito duas vezes na mesma tela.
/** O que o gerente assina, fora a encomenda acima do plano (que tem a própria frase). */
const approvalReasonText = computed(() => (otherApprovalReasons.value.length
  ? managerAuthReason({
    reasons: otherApprovalReasons.value,
    thresholdQ: managerThresholdQ.value,
    discountQ: manualDiscountQ.value,
    houseAccountLimit: props.review?.house_account_limit,
  })
  : ""));

type CheckoutNotice = {
  key: string;
  icon: string;
  accent?: string;
  message: string;
  hint?: string;
  /** `block` é o que segura o Validar: corpo de leitura, âmbar, e o toque que
   *  resolve. `warn` é ressalva da review. Sem tom, é consequência. */
  tone?: "block" | "warn";
  action?: CheckoutAction;
  actions?: CheckoutAction[];
};

function noticeActions(note: CheckoutNotice): CheckoutAction[] {
  return note.actions || (note.action ? [note.action] : []);
}

// Saldo na RETIRADA se recebe no próprio PDV: Encomendas → "Receber e
// entregar", que abre esta mesma tela com o saldo (`balance`). O aviso dizia "registre no Gestor",
// do tempo em que o balcão não recebia encomenda; mandar o operador a outro app
// para um gesto que mora aqui era o desvio.

// AVISOS — o bloqueio primeiro, depois as consequências, depois as ressalvas.
// Só entra o que MUDA de venda para venda: uma linha que aparece em toda venda
// vira moldura e some da vista.
const notices = computed<CheckoutNotice[]>(() => {
  const notes: CheckoutNotice[] = [];
  // 1 · O QUE TRAVA. Vem primeiro e é o único com botão: motivo sem caminho é
  //     beco sem saída, e caminho longe do motivo é o operador procurando.
  const block = ctaBlock.value;
  if (block) notes.push({ key: "block", tone: "block", icon: "lucide:triangle-alert", ...block });
  else if (needsAuth.value) {
    // Sem botão próprio de propósito: o caminho É o botão do rodapé, que neste
    // estado se chama "Pedir autorização". Um segundo botão fazendo o mesmo
    // gesto duplicaria a ação mais delicada da tela — a que chama um gerente.
    // O QUE ele vai assinar. A review manda os códigos (`approval_reasons`) e
    // o diálogo já os traduz; o aviso os ignorava, e o operador tinha de
    // chamar o gerente para só então descobrir o motivo.
    const others = approvalReasonText.value;
    notes.push({
      key: "auth",
      tone: "block",
      icon: "lucide:shield-check",
      // Acima do plano, o aviso nomeia o porquê e os números (D-041): "200 pedidas,
      // 22 planejadas para 17/11". Só o gerente libera.
      message: overPlanLines.value.length
        ? "A encomenda passa do plano. Só o gerente libera."
        : "Esta venda precisa de um gerente.",
      hint: [overPlanText.value, others].filter(Boolean).join(" "),
    });
  }
  // Autorizada: a faixa do gerente não some calada (#2666). Diz quem assinou e o
  // quê, e some junto com a assinatura quando a venda muda (o retrato).
  else if (props.review?.requires_manager_approval && props.managerApproved && props.managerApprovedBy) {
    notes.push({
      key: "auth-ok",
      icon: "lucide:shield-check",
      message: `Autorizada por ${props.managerApprovedBy}.`,
      hint: [overPlanText.value, approvalReasonText.value].filter(Boolean).join(" "),
    });
  }
  // Nada trava: entra quanto pedir à pessoa da vez. É a frase que o operador
  // fala em voz alta, e ela some sozinha quando a conta fecha.
  else if (props.splitNote) {
    notes.push({ key: "split", tone: "block", icon: "lucide:users", message: props.splitNote });
  }
  // O que receber o saldo VAI fazer com a encomenda: a cobrança do cliente que o
  // balcão cancela, a encomenda que sai da tela da cozinha. Frases do servidor.
  for (const note of props.balance?.notices ?? []) {
    notes.push({ key: `balance-${note.key}`, icon: note.icon, message: note.message, ...(note.tone ? { tone: note.tone } : {}) });
  }
  if (hasPixProviderTestTender.value && !pixProviderTestMixed.value && !pixProviderTestExceeded.value) {
    notes.push({
      key: "pix-provider-test",
      tone: "warn",
      icon: "lucide:flask-conical",
      message: pixProviderTestWithinLimitMessage.value,
      ...(props.review ? { hint: `Este pedido de ${props.review.total_display} está dentro do limite.` } : {}),
    });
  }
  // A COZINHA PREPAROU MAIS DO QUE A CONTA COBRA. Fica ao lado do Validar
  // porque é ali que a diferença vira prejuízo: o operador está prestes a cobrar
  // por 1 o que o fogão fez 3 vezes. Não trava a venda — reduzir a linha é
  // gesto legítimo (o cliente desistiu) —, mas ninguém fecha sem ter lido.
  if (kitchenSurplus.value > 0) {
    notes.push({
      key: "kitchen_surplus",
      tone: "warn",
      icon: "lucide:triangle-alert",
      message: `A cozinha preparou ${kitchenSurplus.value} ${kitchenSurplus.value === 1 ? "item" : "itens"} a mais do que esta conta cobra.`,
      hint: "Cancele o envio da linha ou avise o preparo. Se nada mudar, a diferença sai sem pagamento.",
    });
  }
  if (props.items.length && kitchenNote.value) {
    notes.push({
      key: "kitchen",
      icon: "lucide:flame",
      accent: firedUnits.value ? "text-primary" : "",
      message: kitchenNote.value,
    });
  }
  // O troco que SAI COM O ENTREGADOR. Era legenda do próprio campo, lá na coluna
  // que rola; é consequência de finalizar, e por isso mora aqui.
  if (onDelivery.value && props.paymentTenders.some((t) => t.method === "cash")) {
    notes.push({
      key: "courier",
      icon: "lucide:banknote",
      message: props.fulfillmentType === "pickup"
        ? "Dinheiro na retirada. Quando o cliente vier buscar, receba em Encomendas."
        : "Dinheiro pendente. O troco calculado será separado no despacho.",
    });
  }
  if (onDelivery.value && machineTenders.value.length) {
    notes.push({
      key: "delivery-machine",
      icon: "lucide:smartphone-nfc",
      message: props.fulfillmentType === "pickup"
        ? "Cartão na retirada. Quando o cliente vier buscar, receba em Encomendas."
        : "Levar maquininha. O cartão permanece pendente até conferir o comprovante no acerto da entrega.",
    });
  }
  // PEDIR O COMPROVANTE É PEDIR A NOTA — papel ou e-mail, como o CPF. Não
  // existe DANFE nem XML sem NFC-e autorizada, e a regra fiscal do servidor lê
  // estes canais e emite. A frase só promete quando o CONTRATO confirma
  // (`capabilities.receipt_requests_emission`); a redação mora em
  // `presentation/receiptRequest.ts`.
  const receiptNote = receiptRequestNote({
    print: wantsPrintedReceipt.value,
    email: wantsEmailReceipt.value,
    emits: receiptRequestEmits(props.checkoutContract),
  });
  if (receiptNote) {
    notes.push({
      key: "receipt",
      icon: wantsPrintedReceipt.value ? "lucide:printer" : "lucide:mail",
      message: receiptNote,
    });
  }
  // As ressalvas da review entram na MESMA faixa: são o mesmo gesto de leitura,
  // e uma segunda caixa ao lado só ensina o olho a pular as duas.
  for (const [idx, warning] of reviewWarnings.value.entries()) {
    notes.push({ key: `review-${warning.code || idx}`, tone: "warn", icon: "lucide:triangle-alert", message: warning.message });
  }
  return notes;
});

// O que ainda não foi à cozinha e pode ir AGORA, da linha da cozinha (acordeão). Não
// quando a cozinha espera por regra (encomenda de outro dia, Pix ou link a entrar).
const pendingKitchen = computed(() =>
  props.canFireNow && !kitchenDeferred.value && !kitchenWaitsPayment.value
    ? props.items.filter((item) => !item.fired)
    : [],
);
// Os dois desenhos dos avisos: o que trava (caixa) e o resto (linhas iguais).
const blockNotices = computed(() => notices.value.filter((note) => note.tone === "block"));
const lineNotices = computed(() => notices.value.filter((note) => note.tone !== "block"));
const kitchenLine = computed(() => lineNotices.value.find((note) => note.key === "kitchen") ?? null);
const firedKitchen = computed(() => props.items.filter((item) => item.fired));
const kitchenOpen = ref(false);
const remarksOpen = ref(false);
// A linha da cozinha vira acordeão quando há o que mandar agora; senão é linha comum.
const plainLineNotices = computed(() =>
  lineNotices.value.filter((note) => !(note.key === "kitchen" && pendingKitchen.value.length)),
);

// O botão está travado sempre que HÁ motivo — não há segunda lista de regras.
// Era assim que o excedente em cartão escapava: ele avisava, e deixava passar.
const ctaDisabled = computed(() => {
  // Salvar/editar cliente é parte do fechamento: enquanto o resolve está em
  // voo, nem o clique nem o atalho Enter podem concluir com o cadastro antigo.
  if ((!props.balance && !props.items.length) || props.loading || props.lookupBusy) return true;
  if (props.saleBlockedReason) return true;
  // Com a revisão falhada o botão VOLTA a clicar: ele é o retry.
  if (props.reviewFailed) return false;
  if (needsReview.value) return true;
  return ctaBlock.value !== null;
});

function onCta() {
  // O retry passa pelo MESMO `submit` do shell, que já sabe pedir a revisão
  // quando ela falta (`submitSale`: sem review, revisa em vez de fechar). Um
  // caminho paralelo aqui seria um segundo lugar decidindo quando revisar.
  if (props.reviewFailed) { emit("submit"); return; }
  if (needsAuth.value) { managerAuthOpen.value = true; return; }
  proceed();
}
/** O último degrau antes de fechar: a maquininha, quando ela é quem cobra.
 *  Depois da autorização do gerente, nunca antes — o cartão só é passado quando
 *  a venda já está liberada. */
function proceed() {
  if (!onDelivery.value && confirmTenders.value.length) { machineConfirmOpen.value = true; return; }
  emit("submit");
}
function onManagerAuthorize(username: string, pin: string) {
  checkManager({ username, pin });
}
// O crachá é a MESMA autorização, pela outra porta (#2691): o diálogo convidava a
// passar o crachá e a tela não escutava o `authorize-badge`, então o gerente com o
// crachá no pescoço digitava o PIN mesmo assim. O servidor resolve a pessoa pelo
// token, exige a mesma permissão e devolve o mesmo carimbo.
function onManagerBadge(badge: string) {
  checkManager({ badge });
}
function checkManager(approval: ManagerApproval) {
  // Conferido AQUI, com o diálogo aberto: errado, o erro aparece nele e nada
  // adiante (maquininha, "Recebi o Pix") chegou a acontecer.
  const note = overPlanLines.value.length ? overPlanNote.value.trim() : "";
  emit("checkManager", note ? { ...approval, note } : approval, (ok) => {
    if (!ok) return;
    managerAuthOpen.value = false;
    proceed();
  });
}
watch(managerAuthOpen, (open, wasOpen) => {
  if (open && !wasOpen && !props.managerApprovalError) overPlanNote.value = "";
  if (wasOpen && !open && props.managerApprovalError) emit("managerAuthDismissed");
});
function onMachineConfirmed() {
  machineConfirmOpen.value = false;
  if (pixTenders.value.length) emit("confirmPix");
  emit("submit");
}

// Atalhos do shell (pages/index.vue): Enter valida pelo MESMO caminho do clique
// (passa pela porta da autorização gerencial, nunca por fora dela); F6 abre o
// modal de cliente deste checkout.
// A BARRA DE CONTEXTO (topo, em `pages/index.vue`) é quem abre estes três agora.
// Eles saíram da coluna de trabalho porque não são instrumento: quem compra,
// como recebe e se tem desconto são fatos da VENDA, decididos antes, revisados
// de relance. Ficavam aqui empurrando a Nota fiscal para baixo da dobra — as
// perguntas que se faz com o cliente na frente. Os diálogos continuam morando
// neste componente (é ele que tem o estado); só o gatilho subiu.
defineExpose({
  validate: () => { if (!ctaDisabled.value) onCta(); },
  openCustomer: () => { customerSheetOpen.value = true; },
  openFulfillment: () => { if (props.salesMode !== "counter") fulfillmentSheetOpen.value = true; },
  openSchedule: () => { if (props.salesMode !== "counter") scheduleSheetOpen.value = true; },
  openDiscount: () => { if (props.discountTypes.length) discountSheetOpen.value = true; },
  /** O irmão do desconto: os dois Ajustes da conta abrem pela mesma dupla de
   *  teclas. Recusa quando o botão recusa — uma tecla que abre o que o dedo não
   *  abre é a tela dizendo duas coisas ao mesmo tempo. */
  openSplit: () => {
    if (!splitAvailable.value) return;
    splitSheetOpen.value = true;
  },
  /** F liga/desliga "CPF na nota?" — a pergunta fiscal mais feita no balcão.
   *  E LEVA O FOCO ao campo que acabou de aparecer. Sem isso o foco ficava no
   *  `body`, e o shell captura todo dígito fora de input quando há linha de
   *  pagamento selecionada: o operador apertava a tecla, digitava o CPF de
   *  reflexo, e os onze dígitos entravam no numpad — R$ 66,30 virava
   *  R$ 5.299.822,47 com um "TROCO" a condizer. Um Enter depois, por hábito, e a
   *  venda fechava.
   *
   *  Devolve se a tecla teve dono: sem NFC-e no contrato a seção não existe, e
   *  não há o que ligar. */
  toggleCpfOnInvoice: () => {
    if (!supportsFiscalDocument.value) return false;
    const next = !props.wantsCpfOnInvoice;
    emit("update:wantsCpfOnInvoice", next);
    if (next) focusByAriaLabel("CPF que sai na nota");
    return true;
  },
  /** Uma letra digitada no checkout lança a forma correspondente. Devolve se
   *  achou dono — o shell só consome a tecla quando ela virou ação. */
  pressMethodKey: (letter: string) => {
    const ref = Object.keys(methodKeys.value).find((key) => methodKeys.value[key] === letter);
    if (!ref) return false;
    // A tecla da forma bloqueada calava: o operador apertava P, nada
    // acontecia, e apertava de novo achando que a tecla quebrou. O dedo no
    // botão já ouvia o motivo (`addTender`); a tecla ouve o mesmo.
    const awaiting = awaitingReviewReason();
    if (awaiting) {
      toast.info(awaiting);
      return true;
    }
    if (blockedForDelivery(ref)) {
      const handoff = props.fulfillmentType === "pickup" ? "retirada" : "entrega";
      toast.info(`Na ${handoff}, use dinheiro ou cartão na maquininha. Pix Efí exige confirmação automática.`);
      return true;
    }
    if (blockedByLink(ref) || blockedByPixProviderTest(ref)) return true;
    emit("addTender", ref);
    return true;
  },
  /** "=" é o Exato do teclado físico. Passa pela mesma porta do botão: com a
   *  revisão do total em trânsito, a linha assumiria o total interino (sem o
   *  desconto que acabou de mudar) e ninguém a redimensionaria depois. Devolve
   *  se consumiu a tecla. */
  pressExact: () => {
    const awaiting = awaitingReviewReason();
    if (awaiting) {
      toast.info(awaiting);
      return true;
    }
    emit("tenderExact");
    return true;
  },
  /** I e M — os dois canais do comprovante, pela letra. Com o F do CPF, são as
   *  três teclas da seção Nota fiscal, e `methodShortcuts` reserva as três para
   *  que nenhuma forma de pagamento nova as tome pela inicial do rótulo.
   *
   *  Não são teclas de função porque não sobrou nenhuma: F1 é ajuda, F5 é
   *  reload, F11 é tela-cheia (que o quiosque usa) e F12 abre o DevTools ANTES
   *  de a página ver a tecla. De F2 a F10 está tudo tomado.
   *
   *  ⚠️ E não é "E" de e-mail: o E já é a inicial de "Em conta", que aparece
   *  para cliente com conta na casa. Seriam duas ações na mesma tecla, e a
   *  errada dispararia calada — o defeito que as letras das formas de pagamento
   *  acabaram de deixar de ter.
   *
   *  Devolve se a tecla teve dono: sem NFC-e no contrato, a seção não existe e a
   *  letra segue o caminho dela (a busca de produto). */
  pressReceiptKey: (letter: string) => {
    if (!supportsFiscalDocument.value) return false;
    if (letter === "I") { setReceiptChannel("print", !wantsPrintedReceipt.value); return true; }
    if (letter === "M") {
      const next = !wantsEmailReceipt.value;
      setReceiptChannel("email", next);
      // Ligar o canal e não ter onde escrever é um bloqueio a caminho: leva o
      // foco ao campo, como o F faz com o CPF.
      if (next) focusByAriaLabel("E-mail que recebe a nota");
      return true;
    }
    return false;
  },
});
</script>

<template>
  <section class="flex h-full min-h-0 flex-col gap-3">
    <!-- Payment screen (desktop-first, base Odoo POS). Coluna de TRABALHO à
         ESQUERDA em três seções nomeadas — Venda (cliente, desconto),
         Recebimento (retirada/entrega, onde recebe, troco da porta) e
         Pagamento (métodos + numpad com cédulas), com Voltar/Validar no rodapé;
         VALOR gigante à DIREITA (total estável, centrado) + linhas de pagamento
         + troco/restante. -->



    <!-- MAIN — clone Odoo: INSTRUMENTO esquerda, VALOR no meio, CONTEXTO direita.
         As colunas laterais têm LARGURA FIXA de 360px, a mesma do painel do
         carrinho na tela de venda (`md:w-[360px]` em pages/index.vue): a coluna
         de trabalho era uma fração do grid e dava 435px, um instrumento mais
         largo aqui do que lá, com a mesma mão fazendo as duas coisas. Largura
         fixa também é o que faz o teclado não mudar de tamanho conforme a
         janela — músculo de balcão depende de a tecla estar sempre no mesmo
         lugar. O VALOR fica com o resto, que é o que deve respirar.

         A terceira coluna aparece a partir de `lg` e carrega o RESUMO DO PEDIDO.
         Ela ficava em `xl`, e abaixo de 1280px o resumo SUMIA — justo a coluna
         que existe para dizer o que está sendo cobrado. Quem encolhe agora é o
         número do meio, que é grande por ênfase e não por necessidade: ele
         também aparece nas linhas de pagamento e no botão de validar.
         Cliente e recebimento saíram daqui: são fatos do PEDIDO, decididos na
         abertura do atendimento, e agora moram na barra do topo, que segue
         visível durante o checkout. Perguntar de novo aqui era ter o mesmo botão
         em dois lugares da mesma tela. -->
    <!-- DE `md` PARA CIMA, com 600 px de altura ou mais (`tall`), o valor e o Validar estão sempre
         inteiros e à vista: o resto rola dentro da própria coluna. Mais baixo que isso (celular
         deitado), nada muda. De `md` a `lg`, o valor em cima, na largura toda e com a altura dele (no máximo
         metade da tela); embaixo, lado a lado, o instrumento e o pedido. -->
    <div class="flex min-h-0 w-full flex-1 flex-col gap-6 overflow-hidden tall:md:max-lg:grid tall:md:max-lg:grid-cols-2 tall:md:max-lg:grid-rows-[fit-content(50%)_minmax(0,1fr)] tall:md:max-lg:gap-4 lg:flex-row lg:gap-4 xl:gap-6">

      <!-- LEFT · coluna de trabalho, agrupada por SEMÂNTICA (Hyper Focus: chrome
           espalhado não responde "qual é a próxima ação"). Quatro seções, na
           ORDEM DA CONVERSA do balcão: VENDA (quem compra e a que preço),
           RECEBIMENTO (retirada/entrega, onde se recebe, troco da porta),
           PAGAMENTO (métodos + teclado) e NOTA E COMPROVANTE — que é a última
           pergunta que o operador faz, e por isso a última seção, colada no
           Validar. Botões do mesmo grupo têm o mesmo peso.
           `overflow-y-auto`: com a nota aberta a coluna pode passar da altura
           da tela num monitor baixo, e conteúdo cortado sem rolagem é conteúdo
           inalcançável. -->
      <!-- As laterais cedem largura antes do meio: com 360px fixos de cada lado,
           1024px de tela com a barra lateral estendida deixavam ~30px para o
           centro, e o aviso da cozinha virava uma palavra por linha. -->
      <div class="order-2 flex min-h-0 flex-col gap-3 overflow-y-auto lg:order-none lg:w-[clamp(17rem,31%,22.5rem)] lg:shrink-0 @container">
        <!-- PAGAMENTO — o instrumento: métodos (tap = lança o que falta na forma)
             + teclado de valor. Última seção de propósito: desagua no Validar. -->
        <!-- CONTEXTO DA VENDA — quem compra, como recebe, se tem desconto.
             UMA LINHA de chips, não duas seções com cabeçalho. Os três são
             fatos decididos antes e revisados de relance; ocupavam 132px no topo
             da coluna em TODA venda, sendo que a esmagadora maioria é sem
             cliente, sem desconto e retirada — e empurravam a Nota fiscal para
             baixo da dobra, justo as perguntas que se faz com o cliente na
             frente. Aqui custam 36px e continuam mostrando o ESTADO: ver que é
             entrega não exige abrir nada. -->
        <!-- `mt-auto` saiu: ele empurrava a coluna para baixo de quando o
             pagamento era a ÚLTIMA seção. Com a Nota fiscal depois dela, o que
             ele produzia em 1920×1080 era ~170px de espaço morto no topo — e as
             três colunas deixando de compartilhar linha de base. -->
        <!-- AJUSTES DA CONTA — desconto e divisão, ACIMA da forma de pagamento
             porque é essa a ordem da conversa do balcão: primeiro se acerta
             QUANTO a conta vale, depois em QUANTAS PARTES ela sai, e só então
             se encosta num tender. Decidir na ordem inversa é refazer trabalho —
             o desconto muda o valor de cada parte, e ligar a divisão depois de
             lançar dinheiro não reparte o que já está na tela.
             Vinham do rodapé desta coluna, abaixo do teclado: lugar aonde o
             operador só chega DEPOIS de já ter lançado a primeira forma.

             DUAS COLUNAS, e é a forma que os separa. As formas de pagamento são
             uma pilha vertical de linha inteira; estes são um par lado a lado.
             Mesma altura e mesma borda para não virarem outra família visual —
             só o arranjo diz que agem sobre o VALOR, e não que recebem dinheiro.

             Os dois botões permanecem visíveis; sem tipos de desconto no
             contrato, só Desconto fica desabilitado. Na entrega o grupo ganha
             os dois botões que definem quando receber. -->
        <section class="grid gap-1.5" aria-label="Ajustes da conta">
          <div class="grid gap-1.5" :class="balance ? 'grid-cols-1' : 'grid-cols-2'">
            <!-- No saldo da encomenda não há desconto: o preço foi fechado na venda. -->
            <NuxtButton
              v-if="!balance"
              :disabled="!discountTypes.length"
              :title="!discountTypes.length ? 'Nenhum desconto disponível para esta loja' : undefined"
              :color="hasDiscount ? 'primary' : 'neutral'"
              variant="outline"
              icon="i-lucide-tag"
              class="min-w-0"
              :aria-pressed="hasDiscount"
              :aria-label="hasDiscount ? `Desconto de ${discountSummary} na venda. Abrir para alterar` : 'Desconto na venda'"
              @click="discountSheetOpen = true"
            >
              <span class="min-w-0 flex-1 text-left leading-tight">Desconto</span>
              <!-- O BADGE É O ESTADO. Ligado, o botão diz o quanto — ninguém
                   precisa abrir o modal para conferir se há desconto e de que
                   tamanho. Desligado, o mesmo canto carrega o atalho. -->
              <UiBadge v-if="hasDiscount" class="shrink-0 tabular-nums">−{{ discountSummary }}</UiBadge>
              <!-- Coluna estreita (1024px com a barra lateral estendida): o
                   atalho sai antes que o rótulo encolha. -->
              <OperatorKbd
                v-else
                class="hidden @[21.5rem]:inline-flex"
                aria-hidden="true"
              >F9</OperatorKbd>
            </NuxtButton>

            <NuxtButton
              :color="splitActive ? 'primary' : 'neutral'"
              variant="outline"
              icon="i-lucide-users"
              class="min-w-0"
              :disabled="!splitAvailable"
              :title="hasLinkTender
                ? 'O link de pagamento cobra a venda inteira'
                : hasPixProviderTestTender
                  ? 'Durante os testes da Efí, Pix não pode ser dividido'
                  : undefined"
              :aria-pressed="splitActive"
              :aria-label="splitActive
                ? `Conta dividida em ${splitCount}, ${splitPaidCount} de ${splitCount} lançadas. Abrir para alterar`
                : 'Dividir conta'"
              @click="splitSheetOpen = true"
            >
              <span class="min-w-0 flex-1 text-left leading-tight">Dividir conta</span>
              <!-- "3" enquanto armado, "1/3" a partir da primeira parte: ARMADO
                   e EM USO são estados diferentes, e o segundo é o que impede o
                   operador de desligar a divisão sem perceber que já lançou. -->
              <UiBadge v-if="splitActive" class="shrink-0 tabular-nums">{{ splitBadge }}</UiBadge>
              <!-- Mesmo canto do vizinho: ligado, o badge diz o estado;
                   desligado, ele carrega o atalho. -->
              <OperatorKbd
                v-else
                class="hidden @[21.5rem]:inline-flex"
                aria-hidden="true"
              >F10</OperatorKbd>
            </NuxtButton>
          </div>
          <!-- O CUPOM que o cliente trouxe: o mesmo da loja, com as mesmas regras.
               Ligado, o badge diz o código; recusado, o motivo aparece aqui e no
               diálogo, para o operador repetir ao cliente. -->
          <NuxtButton
            v-if="!balance"
            :color="couponApplied ? 'primary' : 'neutral'"
            variant="outline"
            icon="i-lucide-ticket-percent"
            class="min-w-0"
            :aria-pressed="couponApplied"
            :aria-label="couponApplied ? `Cupom ${couponCode} na venda. Abrir para alterar` : 'Cupom'"
            data-pos-coupon-button
            @click="couponSheetOpen = true"
          >
            <span class="min-w-0 flex-1 text-left leading-tight">Cupom</span>
            <UiBadge v-if="couponApplied" class="shrink-0">{{ couponCode }}</UiBadge>
          </NuxtButton>
          <p v-if="couponRefusal && !couponSheetOpen" class="text-xs text-destructive" role="alert" data-pos-coupon-refusal>
            {{ couponRefusal }}
          </p>
        </section>

        <section class="grid gap-1.5" aria-label="Forma de pagamento">
          <h3 class="px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{{ salesMode === "order" ? "Pagamento da encomenda" : "Forma de pagamento" }}</h3>
          <!-- QUANDO COBRAR — a primeira pergunta da encomenda, SOB o título e
               em duas palavras. Os botões moravam na fileira de ações, ao lado
               de Desconto e Dividir, com rótulos longos que truncavam: não dava
               para saber qual era qual. O escolhido é cheio, como o modo
               Balcão/Encomendas. -->
          <div
            v-if="deliveryCollections.length > 1"
            class="flex items-center gap-1"
            role="group"
            aria-label="Quando cobrar"
          >
            <NuxtButton
              v-for="collection in deliveryCollections"
              :key="collection.ref"
              color="neutral"
              variant="outline"
              active-color="primary"
              active-variant="solid"
              :active="paymentCollection === collection.ref"
              :icon="collection.ref === 'terminal' ? 'i-lucide-store' : fulfillmentType === 'pickup' ? 'i-lucide-hand-coins' : 'i-lucide-bike'"
              class="min-w-0 flex-1 justify-center font-semibold leading-tight"
              :aria-pressed="paymentCollection === collection.ref"
              :label="paymentCollectionLabel(collection, salesMode, fulfillmentType)"
              @click="$emit('update:paymentCollection', collection.ref)"
            />
          </div>
          <p v-if="paymentGuidance" class="px-1 text-sm text-muted-foreground" role="status">{{ paymentGuidance }}</p>
          <p
            v-if="pixProviderTest && !hasPixProviderTestTender && (splitActive || hasNonPixTender)"
            class="rounded-md border border-warning/60 bg-warning/10 px-3 py-2 text-sm text-warning"
            role="status"
          >
            Durante os testes da Efí, Pix precisa pagar o total sozinho. Remova as outras formas ou desfaça a divisão para usar Pix.
          </p>

          <div class="flex flex-col gap-1.5">
            <!-- Tocar aqui ADICIONA uma linha; não escolhe "a forma" da venda.
                 O realce seguia `selectedTenderMethod` — o método da linha em
                 EDIÇÃO —, e numa conta dividida em três pagando tudo em dinheiro
                 o "Dinheiro" ficava permanentemente aceso, lendo-se como forma
                 escolhida. Agora o realce é só o anel de foco/hover; quem diz o
                 que está selecionado são as linhas de pagamento, que é onde a
                 seleção de fato mora.

                 Na entrega, as linhas são cobranças pendentes; a confirmação
                 ocorre no acerto do Gestor, separada da devolução do dispositivo. -->
            <NuxtButton
              v-for="method in injectableMethods"
              :key="method.ref"
              :data-payment-method="method.ref"
              color="neutral"
              variant="outline"
              class="justify-start gap-3 px-3 text-left"
              :disabled="!!paymentMethodBlockedReason(method.ref)"
              :title="paymentMethodBlockedReason(method.ref)"
              @click="$emit('addTender', method.ref)"
            >
              <Icon :name="paymentIcon(method.ref)" class="size-5 shrink-0 text-muted-foreground" />
              <span class="flex-1">{{ method.label }}</span>
              <OperatorKbd
                v-if="methodKeys[method.ref]"
                aria-hidden="true"
              >{{ methodKeys[method.ref] }}</OperatorKbd>
            </NuxtButton>
          </div>

          <!-- numpad (dígitos: entrada decimal, vírgula nos centavos) + trilho de
               cédulas à direita (só dinheiro: as 6 notas BR que o cliente entrega) -->
          <div class="flex gap-1.5">
          <div class="grid gap-1.5" :class="cashSelected ? 'flex-[3] basis-0' : 'flex-1'">
          <!-- Teclas h-11/text-xl propositais: números legíveis num console compacto de
               toque. É a exceção de altura declarada da suíte (o numérico do
               Pagamento); o resto dos campos e botões fica na altura `md`. -->
          <div class="grid grid-cols-3 gap-1.5" role="group" aria-label="Teclado de valor">
            <NuxtButton
              v-for="digit in digitKeys"
              :key="digit"
              size="xl"
              color="neutral"
              variant="outline"
              class="h-11 justify-center text-xl font-semibold tabular-nums"
              :disabled="!numpadActive"
              :aria-label="`Dígito ${digit}`"
              :label="digit"
              @click="$emit('tenderDigit', digit)"
            />
            <NuxtButton size="xl" color="neutral" variant="outline" class="h-11 justify-center text-xl font-semibold" :disabled="!numpadActive" aria-label="Vírgula (centavos)" label="," @click="$emit('tenderComma')" />
            <NuxtButton size="xl" color="neutral" variant="outline" class="h-11 justify-center text-xl font-semibold tabular-nums" :disabled="!numpadActive" aria-label="Dígito 0" label="0" @click="$emit('tenderDigit', '0')" />
            <NuxtButton size="xl" color="error" variant="outline" icon="i-lucide-delete" class="h-11 justify-center" :disabled="!numpadActive" aria-label="Apagar um dígito" title="Apaga o último dígito do valor (Backspace)" @click="$emit('tenderBackspace')" />
          </div>
            <!-- Exato: a linha selecionada assume o que as OUTRAS deixam devendo
                 (venda coberta, troco zero) — tecla '='. Limpar (C): zera a linha
                 inteira para digitar; o Backspace apaga um dígito por vez.
                 ⚠️ Os dois saíram de DENTRO da grade de 3 colunas. Lá o "Limpar"
                 vivia numa coluna de dígito — largura de um "7" — com ícone,
                 rótulo e o texto vazando por cima da borda assim que o trilho de
                 cédulas aparecia e estreitava o teclado. Em linha própria, cada
                 um tem metade da largura do teclado e o rótulo cabe em qualquer
                 zoom. Sem `truncate`: rótulo de ação não se corta — "Exa…" não
                 diz nada ao operador (guardrails.copyNeverTruncates). -->
            <div class="grid grid-cols-2 gap-1.5">
            <NuxtButton
              color="neutral"
              variant="outline"
              class="min-w-0 justify-center font-semibold"
              :disabled="!numpadActive || !!awaitingReviewReason()"
              aria-label="Exato: a linha assume o restante"
              :title="awaitingReviewReason() || 'A forma selecionada assume o que falta para cobrir o total (=)'"
              @click="$emit('tenderExact')"
            >
              <span>Exato</span>
              <OperatorKbd aria-hidden="true">=</OperatorKbd>
            </NuxtButton>
            <NuxtButton
              color="neutral"
              variant="outline"
              icon="i-lucide-eraser"
              class="min-w-0 justify-center font-semibold"
              :disabled="!numpadActive"
              aria-label="Limpar: zera o valor da linha"
              title="Zera o valor da linha inteira (o Backspace apaga um dígito)"
              @click="$emit('tenderClear')"
            >
              <span>Limpar</span>
            </NuxtButton>
            </div>
          </div>
          <!-- cédula rail — 4ª coluna (mesma largura das colunas do teclado);
               verde dinheiro + ícone de nota -->
          <div
            v-if="cashSelected"
            class="grid flex-1 basis-0 gap-1.5"
            :style="{ gridTemplateRows: `repeat(${cashNotesQ.length}, minmax(0, 1fr))` }"
            role="group"
            :aria-label="onDelivery ? `Cédulas previstas na ${fulfillmentType === 'pickup' ? 'retirada' : 'entrega'}` : 'Cédulas recebidas'"
          >
            <NuxtButton
              v-for="note in cashNotesQ"
              :key="note"
              color="neutral"
              variant="outline"
              class="h-full justify-center gap-1 font-semibold tabular-nums"
              :disabled="!numpadActive"
              :aria-label="`${onDelivery ? 'Cliente pagará com' : 'Recebi nota de'} ${formatBRL(note)}`"
              @click="$emit('tenderAdd', note)"
            >
              <Icon name="lucide:banknote" class="size-3.5 shrink-0 text-success" />
              {{ cashNoteLabel(note) }}
            </NuxtButton>
          </div>
          </div>
        </section>

        <!-- A NOTA FISCAL SAIU DAQUI. Ela não é instrumento de cobrança: é o
             que sai do pedido, e por isso mora na coluna do PEDIDO, colada
             embaixo do que está sendo cobrado. Aqui ela empurrava o teclado
             para cima e disputava a coluna com ele. -->


        <!-- O MOTIVO DO BOTÃO TRAVADO SAIU DAQUI. Ele era um parágrafo de 12px
             preso entre a Nota fiscal e o Validar, no fim de uma coluna que
             ROLA — num monitor de 768px de altura, com a nota aberta, a frase
             que explicava o bloqueio ficava fora da tela junto com o botão que
             ela explicava. Agora mora na faixa de ALERTAS da coluna do valor,
             que não rola, tem largura de sobra e cabe uma ação de um toque.
             O Voltar/Validar foi para o RODAPÉ FIXO, no fim deste arquivo. -->
      </div>

      <!-- MEIO · o EIXO DA TELA, em três faixas de altura estável: INSTRUÇÕES no
           topo (o que finalizar vai fazer), o VALOR no centro (o número que o
           operador diz em voz alta) e os ALERTAS embaixo (o que falta, com o
           caminho), encostados no rodapé onde o Validar mora.

           Antes, esses três assuntos estavam em quatro lugares diferentes: a
           instrução da cozinha era uma linha de 12px sob o total; os avisos da
           review ficavam soltos no meio da coluna; o motivo do botão travado
           estava lá na coluna da esquerda, apertado entre a Nota fiscal e o
           Validar; e as consequências ("sai na bobina", "o entregador leva o
           troco") viviam como legenda dos próprios campos. Nada disso era lido.

           A regra do lugar único: em cima o que ACONTECE, embaixo o que FALTA.
           Nesta coluna espaço é o que mais sobra, então o texto tem corpo de
           leitura — aviso em 12px ao lado de um número em 96px não é aviso.

           A largura é a que resta das duas colunas fixas; por isso o total
           escala com a janela (no `xl` a faixa do meio é a mais estreita das
           três configurações, e um `text-8xl` ali transbordava). -->
      <!-- `overflow-y-auto`: aviso de bloqueio grande (o CPF da nota da entrega)
           numa tela de 768px empurrava as linhas de pagamento e o RESTANTE para
           fora da coluna — cortados, sem rolagem. -->
      <div class="order-1 flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-y-auto py-1 tall:md:max-lg:col-span-2 lg:order-none">

        <!-- AVISOS — o que finalizar VAI fazer, e o que a review RESSALVA.
             Nada aqui pede ação: o que pede ação mora no rodapé, encostado no
             botão que ele destrava. É esse o corte entre as duas faixas, e não
             a severidade — um aviso com botão longe do botão principal é o
             operador olhando para dois lugares na mesma decisão. -->
        <!-- OS AVISOS EM DOIS DESENHOS (dono, 03/11/2026). O que TRAVA é a única caixa,
             em destaque. O resto é uma lista de linhas IGUAIS (mesmo corpo, mesmo
             espaço, mesma cor de texto): o que muda é só o ícone. A ressalva de item é
             a última linha, e abre a frase no toque. -->
        <div
          v-if="notices.length || remarks.length"
          class="flex shrink-0 flex-col gap-2 tall:md:min-h-0 tall:md:shrink tall:md:overflow-y-auto"
          role="group"
          aria-label="Avisos"
          aria-live="polite"
        >
          <ul v-if="blockNotices.length" class="flex flex-col gap-1.5">
            <li
              v-for="note in blockNotices"
              :key="note.key"
              class="flex flex-wrap items-center gap-3 rounded-md border border-warning bg-warning/10 p-3 text-warning"
            >
              <Icon :name="note.icon" class="size-6 shrink-0" :class="note.accent || ''" />
              <!-- O porquê leva os números (os dois do plano, o valor do desconto): letra
                   menor, nunca mais clara. Com `opacity-80` o âmbar sobre o âmbar dava
                   3,7:1, abaixo do mínimo (auditoria da prévia do WP-E2). -->
              <span class="min-w-0 flex-1">
                <span class="block text-lg leading-snug font-semibold">{{ note.message }}</span>
                <span v-if="note.hint" class="mt-0.5 block text-sm leading-snug">{{ note.hint }}</span>
              </span>
              <!-- O toque que resolve vai EMBAIXO da frase, na largura toda do aviso. -->
              <div v-if="noticeActions(note).length" class="flex w-full flex-wrap gap-2">
                <NuxtButton
                  v-for="action in noticeActions(note)"
                  :key="action.label"
                  size="xl"
                  color="neutral" variant="outline"
                  class="h-auto min-h-8 max-w-full whitespace-normal py-2 text-left"
                  @click="action.run()"
                >
                  {{ action.label }}
                </NuxtButton>
              </div>
            </li>
          </ul>
          <ul v-if="lineNotices.length || remarks.length" class="flex flex-col" data-checkout-lines>
            <!-- A COZINHA, quando há o que mandar agora: a mesma linha, que abre o modal
                 da cozinha (dono, 03/11/2026: modal, no desktop e no celular). Os itens
                 também vão sozinhos ao Validar. -->
            <li v-if="kitchenLine && pendingKitchen.length">
              <NuxtButton
                color="neutral"
                variant="ghost"
                block
                :icon="kitchenLine.icon.replace('lucide:', 'i-lucide-')"
                trailing-icon="i-lucide-chevron-right"
                class="h-auto min-h-9 justify-start gap-2.5 px-1 py-1.5 text-sm leading-snug font-normal text-default"
                :ui="{ leadingIcon: `size-4 ${kitchenLine.accent || 'text-muted'}`, trailingIcon: 'ms-auto size-4 text-muted' }"
                data-checkout-kitchen
                @click="kitchenOpen = true"
              >
                <!-- No slot, e não no `label`: o rótulo do botão corta numa linha, e
                     "Ao finalizar, o item vai…" saía cortado em 1024 px (PDV-16). -->
                <span class="min-w-0 flex-1 text-left whitespace-normal" data-checkout-kitchen-message>{{ kitchenLine.message }}</span>
              </NuxtButton>
            </li>
            <li
              v-for="note in plainLineNotices"
              :key="note.key"
              class="flex flex-wrap items-start gap-2.5 px-1 py-1.5 text-sm leading-snug text-default"
              :data-checkout-line="note.key"
            >
              <Icon
                :name="note.icon"
                class="mt-0.5 size-4 shrink-0"
                :class="note.accent || (note.tone === 'warn' ? 'text-warning' : 'text-muted')"
              />
              <span class="min-w-0 flex-1">
                <span class="block">{{ note.message }}</span>
                <span v-if="note.hint" class="mt-0.5 block text-xs text-muted">{{ note.hint }}</span>
              </span>
              <div v-if="noticeActions(note).length" class="flex w-full flex-wrap gap-2 pl-6.5">
                <NuxtButton
                  v-for="action in noticeActions(note)"
                  :key="action.label"
                  color="neutral" variant="outline"
                  class="h-auto min-h-11 max-w-full whitespace-normal text-left"
                  @click="action.run()"
                >
                  {{ action.label }}
                </NuxtButton>
              </div>
            </li>
            <!-- A ressalva de item: a mesma linha, que abre o modal das ressalvas. O item da
                 conta leva o mesmo ⚠. Não trava nada: a venda vale. -->
            <li v-if="remarks.length">
              <NuxtButton
                color="neutral"
                variant="ghost"
                block
                icon="i-lucide-triangle-alert"
                trailing-icon="i-lucide-chevron-right"
                :label="remarks.length === 1 ? '1 ressalva nos itens' : `${remarks.length} ressalvas nos itens`"
                class="min-h-9 justify-start gap-2.5 px-1 py-1.5 text-sm leading-snug font-normal text-default"
                :ui="{ leadingIcon: 'size-4 text-warning', trailingIcon: 'ms-auto size-4 text-muted', label: 'text-left' }"
                data-checkout-remarks
                @click="remarksOpen = true"
              />
            </li>
          </ul>
        </div>

        <!-- O NÚMERO QUE MUDA É O HERÓI. O total é estável — o operador já o leu
             em voz alta na tela de venda, e ele volta nas linhas de pagamento e
             no resumo à direita. O TROCO não: ele nasce agora, é dito agora, e
             é dinheiro que sai da gaveta. Ele ocupava `text-3xl` num canto
             enquanto o total, três vezes maior, dominava a tela — a hierarquia
             invertida bem na hora em que o erro custa dinheiro de verdade.
             Com troco na mesa, os dois trocam de lugar; o total não some, só
             recolhe para uma linha de conferência.
             A altura do número é o piso da seção: quem cede são os avisos e as formas
             de pagamento, que rolam. Com pouca altura no tablet, o valor recolhe para uma
             linha, e o espaço vai para o aviso que trava a venda. -->
        <section
          class="flex min-h-0 flex-1 flex-col items-center justify-center text-center tall:md:flex-[1_0_auto] tall:md:max-lg:[@media(max-height:719px)]:flex-row tall:md:max-lg:[@media(max-height:719px)]:flex-wrap tall:md:max-lg:[@media(max-height:719px)]:items-baseline tall:md:max-lg:[@media(max-height:719px)]:gap-x-3"
          :aria-label="payState === 'change' ? 'Troco' : totalLabel"
          :aria-busy="payState === 'pending' && !reviewFailed ? 'true' : undefined"
          aria-live="polite"
          data-pos-total
          :data-pos-total-state="totalConfirmed ? 'confirmed' : reviewFailed ? 'failed' : 'calculating'"
        >
          <p class="text-xs font-medium uppercase tracking-wide" :class="payState === 'change' ? 'text-primary' : 'text-muted-foreground'">
            {{ payState === "change" ? changeTitle : totalLabel }}
          </p>
          <!-- Sem a revisão do servidor, NENHUM número no lugar do total: o
               que aparece é o estado (ver `needsReview`). -->
          <template v-if="!totalConfirmed">
            <p
              v-if="reviewFailed"
              class="mt-1 text-3xl font-semibold text-destructive xl:text-4xl"
              data-pos-total-failed
            >
              Total não calculado
            </p>
            <p
              v-else
              class="mt-1 flex items-center gap-3 text-3xl font-semibold text-muted-foreground xl:text-4xl"
              data-pos-total-calculating
            >
              <Icon name="lucide:loader-circle" class="size-7 shrink-0 animate-spin motion-reduce:animate-none xl:size-9" aria-hidden="true" />
              Calculando…
            </p>
            <p class="mt-2 max-w-md text-sm text-muted-foreground">
              {{ reviewFailed
                ? (reviewFailureReason || "Confira a conexão e toque em Tentar de novo.")
                : "A cobrança libera quando o total chegar." }}
            </p>
          </template>
          <template v-else>
            <p
              class="text-4xl font-bold tabular-nums tracking-tight xl:text-6xl 2xl:text-8xl"
              :class="payState === 'change' ? 'text-primary' : ''"
            >
              {{ payState === "change" ? formatBRL(changeToGiveQ) : totalDisplay }}
            </p>
            <p v-if="payState === 'change'" class="mt-2 text-sm tabular-nums text-muted-foreground">
              {{ totalLabel }} {{ totalDisplay }}
            </p>
            <p v-if="splitNow?.given" class="mt-1 text-sm tabular-nums text-muted-foreground" data-pos-change-given>{{ splitNow.given }}.</p>
          </template>
        </section>

        <!-- linhas de pagamento + troco/restante -->
        <div v-if="tenderLines.length" class="shrink-0 border-t pt-3 tall:md:min-h-0 tall:md:shrink tall:md:overflow-y-auto" data-pos-tender-lines>
          <ul class="flex flex-col gap-1.5">
            <!-- SELECIONAR e REMOVER são irmãos, não pai e filho. O remover
                 era um `<button>` dentro do `<button>` da linha: markup
                 inválido, nome acessível da linha contaminado pelo do remover, e
                 o gesto que APAGA uma forma de pagamento dividindo alvo com o
                 que apenas a seleciona — separados só por um `@click.stop`. -->
            <li
              v-for="(tender, idx) in tenderLines"
              :key="idx"
              class="flex min-h-8 items-center gap-1 rounded-md border pr-1 transition"
              :class="idx === selectedTenderIndex ? 'border-primary bg-primary/5' : 'hover:bg-accent/60'"
            >
              <NuxtButton
                color="neutral"
                variant="ghost"
                class="min-h-8 min-w-0 flex-1 flex-wrap justify-between gap-x-2 self-stretch rounded-r-none px-3 py-1 text-left hover:bg-transparent"
                :aria-current="idx === selectedTenderIndex ? 'true' : undefined"
                :aria-label="`Editar ${tender.label} de ${tender.amountDisplay}${lineOwner[idx]}`"
                @click="$emit('selectTender', idx)"
              >
                <span class="flex min-w-0 items-center gap-2 text-sm font-medium">
                  <Icon :name="tender.icon" class="size-4 shrink-0" />
                  <span class="leading-tight">{{ tender.label }}<span class="font-normal text-muted-foreground" data-pos-line-owner>{{ lineOwner[idx] }}</span></span>
                </span>
                <strong class="shrink-0 text-lg tabular-nums">{{ tender.amountDisplay }}</strong>
              </NuxtButton>
              <NuxtButton
                color="error"
                variant="ghost"
                icon="i-lucide-x"
                square
                class="shrink-0"
                :aria-label="`Remover ${tender.label} de ${tender.amountDisplay}`"
                @click="$emit('removeTender', idx)"
              />
            </li>
            <template v-for="(part, person) in splitParts" :key="`parte-${person}`">
              <li v-if="part.missingQ > 0" class="px-3 text-sm tabular-nums text-muted-foreground" data-pos-part-missing>Pessoa {{ person + 1 }} · falta {{ formatBRL(part.missingQ) }}</li>
            </template>
          </ul>
          <!-- O que FALTA. O rótulo e o número precisam concordar: com o total
               coberto era "Pago R$ 0,00", que se lê como "não pagou nada" justo
               quando o cliente acabou de entregar o dinheiro. O que zera ali é o
               que falta, então o rótulo é "Restante".
               Com troco na mesa esta linha se cala — o troco virou o herói ali
               em cima, e o mesmo número em dois tamanhos na mesma coluna é o
               operador procurando qual dos dois vale. -->
          <!-- ⚠️ `flex-wrap`: o número é grande e a coluna do meio encolhe. Em
               1024px (e em qualquer zoom que aperte a coluna) "RESTANTE" mais um
               valor em `text-3xl` não cabiam na linha — e como texto não quebra
               nem encolhe sozinho, o valor VAZAVA por cima do botão Validar, na
               coluna vizinha. Quebrando, o número desce para a própria linha em
               vez de invadir o botão que fecha a venda. -->
          <div v-if="(payState !== 'change' || !paymentCovered) && paymentCollection !== 'on_delivery'" class="mt-2 flex flex-wrap items-baseline justify-between gap-x-2 px-1">
            <span class="shrink-0 text-sm font-medium uppercase tracking-wide text-muted-foreground">Restante</span>
            <strong
              class="ml-auto text-3xl font-bold tabular-nums"
              :class="payState === 'ready' || payState === 'pending' ? 'text-muted-foreground' : ''"
            >
              <!-- O restante é o total menos o lançado: sem total, não há restante. -->
              <template v-if="payState === 'pending'"><span class="text-base font-medium">espera o total</span></template>
              <template v-else>{{ formatBRL(Math.max(0, paymentRemainingQ)) }}</template>
            </strong>
          </div>
        </div>

        <!-- A FAIXA DE ALERTAS SAIU DAQUI para o RODAPÉ. O que trava o Validar
             tem que ser lido ao lado do Validar: aqui embaixo, a frase e o botão
             que ela explica ficavam a meia tela de distância um do outro, e o
             olho que vai para o botão não passava por ela. -->
      </div>

      <!-- DIREITA · CONTEXTO — a coluna que faltava. Medido em 1440×900 antes
           dela: o bloco do valor ocupava 893×815 para mostrar UM número, e o
           checkout não dizia em momento nenhum O QUE estava sendo cobrado. O
           operador saía da tela de venda, onde via a lista, e chegava numa tela
           onde a lista não existe mais — bem na hora em que o cliente pergunta
           "por que deu isso?".

           Aqui ficam os três fatos da venda (cliente, recebimento, desconto —
           os mesmos `contextEntries` dos chips, agora com rótulo) e o RESUMO DO
           PEDIDO. Largura fixa de 360px, igual à do carrinho na tela de venda:
           é a mesma lista, no mesmo lugar da tela, com a mesma medida. -->
      <!-- A coluna do PEDIDO deixou de ser `hidden` abaixo de `lg`. Ela guarda
           agora a Nota fiscal, e uma coluna que some leva as três perguntas
           fiscais com ela — abaixo de 1024px o operador não teria onde dizer
           "CPF na nota?". Agora as três colunas empilham em vez de sumir: o
           corte de layout virou `lg`, e abaixo dele a tela é uma coluna só. -->
      <div class="order-3 flex min-h-0 flex-col gap-3 overflow-y-auto lg:order-none lg:w-[clamp(16rem,28%,22.5rem)] lg:shrink-0">
        <!-- O que rola: o pedido e a nota. O Validar fica fora, no pé da coluna. -->
        <div class="flex min-h-0 flex-1 flex-col gap-3 max-md:contents [@media(max-height:599px)]:contents tall:md:overflow-y-auto">
        <!-- RESUMO DO PEDIDO — a lista, e o que a soma dela vira. Sem stepper e
             sem lixeira: aqui não se edita o pedido (para isso existe o Voltar),
             só se confere. Rola quando a comanda é grande; subtotal, desconto e
             taxa ficam colados embaixo, fora da rolagem. -->
        <!-- A ENCOMENDA, no saldo: de quem é, o que foi pedido e a conta que fecha
             no que falta receber. Os números são do servidor; aqui só se confere. -->
        <section v-if="balance" class="flex min-h-0 flex-1 flex-col gap-1.5 tall:md:max-lg:flex-[1_0_auto]" aria-label="Resumo da encomenda" data-balance-summary>
          <h3 class="flex items-baseline gap-2 px-1">
            <span class="text-xs font-medium uppercase tracking-wide text-muted-foreground">Encomenda {{ balance.orderRef }}</span>
          </h3>
          <div class="flex min-h-0 flex-1 flex-col rounded-md border bg-card">
            <p class="border-b px-3 py-2 text-sm font-semibold" data-balance-customer>{{ balance.customerName }}</p>
            <ul v-if="balance.lines.length" class="min-h-0 flex-1 divide-y overflow-y-auto">
              <li v-for="line in balance.lines" :key="line.key" class="flex items-baseline gap-2 px-3 py-2">
                <span class="min-w-6 shrink-0 text-sm font-semibold tabular-nums text-muted-foreground">{{ line.qtyLabel }}</span>
                <span class="min-w-0 flex-1 text-sm">{{ line.name }}</span>
                <strong class="shrink-0 text-sm font-semibold tabular-nums">{{ line.totalDisplay }}</strong>
              </li>
            </ul>
            <dl class="grid gap-1 border-t px-3 py-2 text-sm" data-balance-totals>
              <!-- Os itens vêm a preço de tabela: o desconto mora na própria linha,
                   para os itens, o desconto e o total fecharem a conta à vista. -->
              <div
                v-for="adjustment in balance.adjustments"
                :key="adjustment.key"
                class="flex items-baseline justify-between gap-2 text-primary"
                data-balance-adjustment
              >
                <dt>{{ adjustment.label }}</dt>
                <dd class="tabular-nums">{{ adjustment.amountDisplay }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2">
                <dt class="text-muted-foreground">Total da encomenda</dt>
                <dd class="tabular-nums">{{ balance.orderTotalDisplay }}</dd>
              </div>
              <div v-if="balance.paidDisplay" class="flex items-baseline justify-between gap-2">
                <dt class="text-muted-foreground">Já pago</dt>
                <dd class="tabular-nums">{{ balance.paidDisplay }}</dd>
              </div>
              <div class="flex items-baseline justify-between gap-2 border-t pt-1 font-semibold">
                <dt>A receber</dt>
                <dd class="tabular-nums">{{ balance.amountDisplay }}</dd>
              </div>
            </dl>
          </div>
        </section>
        <section v-else class="flex min-h-0 flex-1 flex-col gap-1.5 tall:md:max-lg:flex-[1_0_auto]" aria-label="Resumo do pedido">
          <h3 class="flex items-baseline gap-2 px-1">
            <span class="text-xs font-medium uppercase tracking-wide text-muted-foreground">Resumo do pedido</span>
            <span v-if="summaryUnits" class="ml-auto text-xs tabular-nums text-muted-foreground">
              {{ summaryUnits }} {{ summaryUnits === 1 ? "item" : "itens" }}
            </span>
          </h3>

          <div class="flex min-h-0 flex-1 flex-col rounded-md border bg-card">
            <ul v-if="summaryLines.length" class="min-h-0 flex-1 divide-y overflow-y-auto">
              <li v-for="line in summaryLines" :key="line.lineId" class="px-3 py-2">
                <div class="flex items-baseline gap-2">
                  <span class="min-w-6 shrink-0 text-sm font-semibold tabular-nums text-muted-foreground">{{ line.qtyLabel }}</span>
                  <!-- Foguinho só no que JÁ está na cozinha; sem ícone, vai ao finalizar. -->
                  <Icon
                    v-if="line.fired"
                    name="lucide:flame"
                    class="size-3.5 shrink-0 self-center text-primary"
                    aria-label="Na cozinha"
                    data-summary-kitchen
                  />
                  <!-- O nome QUEBRA linha, nunca corta: é o que o operador confere com o
                       cliente na hora de cobrar, e no toque não há `title` que o mostre
                       ("Bague…" a 1024 px, sonda viva de texto cortado). -->
                  <span class="min-w-0 flex-1 wrap-anywhere text-sm" :title="line.remark || undefined" data-summary-name>{{ line.name }}</span>
                  <Icon
                    v-if="line.remark"
                    name="lucide:triangle-alert"
                    class="size-3.5 shrink-0 self-center text-warning"
                    :aria-label="line.remark"
                    data-summary-remark
                  />
                  <!-- O riscado mora EMBAIXO do cobrado, na coluna do preço (como na lista
                       de produtos): ao lado, ele tirava do nome a largura de um preço. -->
                  <span class="flex shrink-0 flex-col items-end" data-summary-price>
                    <strong class="text-sm font-semibold tabular-nums">{{ line.totalDisplay }}</strong>
                    <span
                      v-if="line.listDisplay"
                      class="text-xs tabular-nums text-muted-foreground line-through"
                    >{{ line.listDisplay }}</span>
                  </span>
                </div>
                <!-- POR QUE está mais barato. Riscar o preço sem dizer o motivo
                     transfere para o operador a pergunta que o cliente acabou de
                     fazer. É o mesmo idioma do resumo da loja. -->
                <p v-if="line.discountLabel" class="mt-0.5 flex items-center gap-1 pl-8 text-xs text-primary">
                  <Icon name="lucide:tag" class="size-3 shrink-0" />
                  {{ line.discountLabel }}
                </p>
              </li>
            </ul>
            <p v-else class="flex flex-1 items-center justify-center px-3 py-6 text-center text-sm text-muted-foreground">
              Nada lançado nesta comanda.
            </p>

            <!-- O BLOCO DE TOTAIS só existe quando há o que EXPLICAR: sem
                 desconto e sem taxa, o total é a soma das linhas e o herói já o
                 diz em 96px — repeti-lo aqui é uma linha que não informa nada.
                 Frete grátis pela loja conta como o que explicar (P2-21): a
                 entrega sem taxa diz "Grátis" e por qual regra.
                 Quando aparece, FECHA a própria conta (termina no Total): um
                 bloco que abre a aritmética e não a fecha obriga o operador a
                 somar de cabeça com o cliente perguntando. -->
            <dl
              v-if="review && (review.discount_q > 0 || review.delivery_fee_q > 0 || review.delivery_fee_waiver)"
              class="grid gap-1 border-t px-3 py-2 text-sm"
            >
              <!-- CADA DESCONTO NA SUA LINHA, com o escopo no rótulo.
                   Um mecanismo, dois escopos: o que o operador deu no ITEM (no
                   carrinho) e o que deu na VENDA (no F8 aqui do lado). Somam o
                   `discount_q`, e o servidor publica os dois separados.

                   ⚠️ Isto fecha um vão que a tela tinha e não explicava: as
                   linhas acima são listadas pelo preço COBRADO, e o `Subtotal` é
                   a soma dos `unit_price_q` — PRÉ desconto manual de linha. Com
                   uma cortesia por item, somar as linhas com o olho não dava o
                   Subtotal, dava o Total. A conta fechava, mas só para quem
                   soubesse que o desconto ali dentro tinha duas origens. Agora a
                   diferença tem nome.

                   ⚠️ E houve um erro pior antes disso: "Desconto nos itens" era
                   calculado na TELA como etiqueta − cobrado, e o cobrado já
                   refletia a cortesia de linha. Ela e "Desconto do operador"
                   exibiam o MESMO número, uma acima e outra abaixo do Subtotal.
                   Os dois números agora vêm do servidor e são disjuntos. -->
              <template v-if="review">
                <div class="flex items-baseline justify-between gap-2">
                  <dt class="text-muted-foreground">Subtotal</dt>
                  <dd class="tabular-nums">{{ review.subtotal_display }}</dd>
                </div>
                <template v-if="discountByScope">
                  <div v-if="review.line_discount_q > 0" class="flex items-baseline justify-between gap-2 text-primary">
                    <dt>Desconto nos itens</dt>
                    <dd class="tabular-nums">−{{ review.line_discount_display }}</dd>
                  </div>
                  <div v-if="review.order_discount_q > 0" class="flex items-baseline justify-between gap-2 text-primary">
                    <dt>Desconto na venda</dt>
                    <dd class="tabular-nums">−{{ review.order_discount_display }}</dd>
                  </div>
                </template>
                <!-- A review não separou os escopos (payload em voo no meio de um
                     deploy): a linha volta a ser uma só. Um bloco que abre
                     "Subtotal" e "Taxa" e ESCONDE o desconto não fica incompleto
                     — fica MENTINDO, porque as três linhas visíveis deixam de
                     somar o total. Somar errado é pior do que detalhar de menos. -->
                <div v-else-if="review.discount_q > 0" class="flex items-baseline justify-between gap-2 text-primary">
                  <dt>Descontos</dt>
                  <dd class="tabular-nums">−{{ review.discount_display }}</dd>
                </div>
                <div v-if="review.delivery_fee_q > 0 || review.delivery_fee_waiver" class="flex flex-wrap items-baseline justify-between gap-x-2" data-pos-delivery-fee-row>
                  <dt class="text-muted-foreground">Taxa de entrega</dt>
                  <dd class="tabular-nums">{{ review.delivery_fee_q > 0 ? review.delivery_fee_display : "Grátis" }}</dd>
                  <!-- Por que a taxa saiu grátis (ou menor): a regra da loja que
                       renunciou, pelo nome. O operador responde ao cliente sem
                       abrir o Admin (P2-21). -->
                  <dd v-if="review.delivery_fee_waiver" class="basis-full text-xs text-primary">
                    {{ deliveryFeeWaiverShort(review.delivery_fee_waiver) }}
                  </dd>
                </div>
                <div class="flex items-baseline justify-between gap-2 border-t pt-1 font-semibold">
                  <dt>Total</dt>
                  <dd class="tabular-nums">{{ review.total_display }}</dd>
                </div>
              </template>
            </dl>
            <!-- O QUE A VENDA VAI FAZER COM O CADASTRO, dito no resumo e não só
                 junto do campo: quem fecha pelo teclado nunca viu o popover, e
                 ninguém deve descobrir depois que um cadastro mudou. Desfazer é
                 o mesmo interruptor, na seção Nota fiscal logo abaixo. -->
            <ul v-if="receiptSaveLines.length" class="grid gap-1 border-t px-3 py-2" aria-label="Cadastro do cliente">
              <li
                v-for="line in receiptSaveLines"
                :key="line"
                class="flex items-start gap-1.5 text-xs text-muted-foreground"
              >
                <Icon name="lucide:user-round-check" class="mt-0.5 size-3.5 shrink-0" />
                <span>{{ line }}</span>
              </li>
            </ul>
          </div>
        </section>

        <!-- NOTA FISCAL — a última pergunta do balcão, no lugar em que ela é
             feita, e na ordem em que se fala: "CPF na nota? Impressa? Por
             e-mail?".

             São TRÊS ESTADOS, não três comandos — por isso switch, e não botão
             com check. E nenhum deles é "emitir ou não": isso é da regra do
             servidor. Estes três perguntam o que é do CLIENTE, e o operador só
             transmite. Cada um nasce da preferência dele (`fiscal_prefs`), e o
             campo que revela vem pré-preenchido do cadastro — editável, valendo
             só nesta venda. -->
        <section v-if="supportsFiscalDocument" class="grid shrink-0 gap-1.5" aria-label="Nota fiscal">
          <h3 class="px-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Nota fiscal</h3>
          <div class="divide-y rounded-md border bg-card">

            <!-- 1 · CPF na nota -->
            <div class="grid gap-2 p-3">
              <label class="flex cursor-pointer items-center justify-between gap-3">
                <span class="flex min-w-0 items-center gap-2 text-sm font-medium">
                  <Icon name="lucide:receipt-text" class="size-4 shrink-0 text-muted-foreground" />
                  CPF na nota?
                </span>
                <OperatorKbd class="ml-auto" aria-hidden="true">F</OperatorKbd>
                <UiSwitch
                  :model-value="wantsCpfOnInvoice"
                  aria-label="CPF na nota"
                  @update:model-value="$emit('update:wantsCpfOnInvoice', $event)"
                />
              </label>
              <template v-if="wantsCpfOnInvoice">

                  <UiInput
                    :model-value="invoiceTaxIdMasked"
                    inputmode="numeric"
                    class="h-8 tabular-nums"
                    placeholder="000.000.000-00"
                    aria-label="CPF que sai na nota"
                    :maxlength="18"
                    @update:model-value="$emit('update:invoiceTaxId', String($event || '').replace(/\D/g, '').slice(0, 14))"
                  />

                <!-- Eco do documento: o operador lê de volta o que vai sair e diz
                     ao cliente. Sem isto, "pôs o meu?" não tem resposta na tela. -->
                <p class="flex items-center gap-1.5 text-xs" :class="taxIdEcho.ok ? 'text-muted-foreground' : 'text-warning'">
                  <Icon :name="taxIdEcho.ok ? 'lucide:check' : 'lucide:triangle-alert'" class="size-3.5 shrink-0" />
                  {{ taxIdEcho.text }}
                </p>
                <p v-if="taxIdIsFromCadastro" class="text-xs text-muted-foreground">
                  Do cadastro do cliente.
                </p>
              </template>
            </div>

            <!-- 2 · Impressa. Sem campo: a resposta é a bobina. -->
            <div class="p-3">
              <label class="flex cursor-pointer items-center justify-between gap-3">
                <span class="flex min-w-0 items-center gap-2 text-sm font-medium">
                  <Icon name="lucide:printer" class="size-4 shrink-0 text-muted-foreground" />
                  Impressa?
                </span>
                <OperatorKbd class="ml-auto" aria-hidden="true">I</OperatorKbd>
                <UiSwitch
                  :model-value="wantsPrintedReceipt"
                  aria-label="Nota impressa"
                  @update:model-value="setReceiptChannel('print', $event)"
                />
              </label>
              <!-- A consequência ("sai na bobina") subiu para as instruções: é o
                   que finalizar VAI fazer, e o operador precisa disso à vista, não
                   em 12px dentro de um switch. -->
            </div>

            <!-- 3 · Por e-mail -->
            <div class="grid gap-2 p-3">
              <label class="flex cursor-pointer items-center justify-between gap-3">
                <span class="flex min-w-0 items-center gap-2 text-sm font-medium">
                  <Icon name="lucide:mail" class="size-4 shrink-0 text-muted-foreground" />
                  Por e-mail?
                </span>
                <OperatorKbd class="ml-auto" aria-hidden="true">M</OperatorKbd>
                <UiSwitch
                  :model-value="wantsEmailReceipt"
                  aria-label="Nota por e-mail"
                  @update:model-value="setReceiptChannel('email', $event)"
                />
              </label>
              <template v-if="wantsEmailReceipt">

                  <UiInput
                    :model-value="receiptEmail"
                    type="email"
                    class="h-8"
                    :placeholder="customerEmail || 'cliente@email.com'"
                    aria-label="E-mail que recebe a nota"
                    @update:model-value="$emit('update:receiptEmail', String($event || ''))"
                  />

                <p v-if="!receiptEmail.trim() && customerEmail.trim()" class="text-xs text-muted-foreground">
                  Sem preencher, vai para <span class="font-medium text-foreground">{{ customerEmail }}</span>.
                </p>
                <p v-else-if="emailIsFromCadastro" class="text-xs text-muted-foreground">
                  Do cadastro do cliente.
                </p>
              </template>
            </div>

          </div>
        </section>
        </div>

        <!-- VALIDAR — fixo no fim da COLUNA DO PEDIDO, e não numa barra que
             atravessa a tela. A barra inteira roubava a largura das três colunas
             para carregar dois botões, e punha uma faixa horizontal cortando o
             desenho justamente embaixo do valor.
             Aqui ele encerra a coluna que responde "o que estou cobrando": a
             lista, o que ela soma, o que sai na nota e, por fim, o botão que
             fecha. É a ordem da leitura, de cima para baixo, numa coluna só.

             O VOLTAR não está aqui. Ele já existe na barra do topo — a mesma
             setinha de todas as telas do sistema — e um segundo botão de voltar
             ao lado do que FECHA a venda é o clique errado do balcão cheio.
             O Esc continua valendo. -->
        <NuxtButton
          size="xl"
          class="h-14 w-full shrink-0 gap-2 text-base"
          data-payment-cta
          :disabled="ctaDisabled"
          :loading="(loading || needsReview) && !reviewFailed"
          @click="onCta"
        >
          {{ ctaLabel }}
          <OperatorKbd variant="inverse" aria-hidden="true">Enter</OperatorKbd>
        </NuxtButton>
      </div>
    </div>


  </section>

  <!-- RECEBIMENTO — a mesma caixa que a abertura da comanda usa. O checkout
       agora REVÊ o que foi decidido no começo do atendimento, em vez de ser o
       único lugar onde a pergunta existe. -->
  <PosFulfillmentModal
    v-if="salesMode !== 'counter'"
    v-model:open="fulfillmentSheetOpen"
    :fulfillment-options="fulfillmentOptions"
    :fulfillment-type="fulfillmentType"
    :fulfillment-confirmed="fulfillmentConfirmed"
    @update:fulfillment-confirmed="$emit('update:fulfillmentConfirmed', $event)"
    :saved-addresses="savedAddresses"
    :address-autocomplete="addressAutocomplete"
    :delivery-address="deliveryAddress"
    :delivery-address-structured="deliveryAddressStructured"
    :delivery-street-number="deliveryStreetNumber"
    :delivery-neighborhood="deliveryNeighborhood"
    :delivery-complement="deliveryComplement"
    :delivery-instructions="deliveryInstructions"
    :schedule-label="scheduleChipLabel"
    :delivery-fee-override="deliveryFeeOverride"
    :delivery-fee-override-input="deliveryFeeOverrideInput"
    :delivery-fee-q="deliveryFeeQ"
    :delivery-fee-source="deliveryFeeSource"
    :delivery-fee-waiver="review?.delivery_fee_waiver ?? null"
    :delivery-fee-status="review ? 'resolved' : reviewFailed ? 'failed' : 'calculating'"
    :delivery-distance-km="deliveryDistanceKm"
    :order-notes="orderNotes"
    :can-restore-address="canRestoreAddress"
    @update:fulfillment-type="$emit('update:fulfillmentType', $event)"
    @update:delivery-address="$emit('update:deliveryAddress', $event)"
    @update:delivery-address-structured="$emit('update:deliveryAddressStructured', $event)"
    @update:delivery-street-number="$emit('update:deliveryStreetNumber', $event)"
    @update:delivery-neighborhood="$emit('update:deliveryNeighborhood', $event)"
    @update:delivery-complement="$emit('update:deliveryComplement', $event)"
    @update:delivery-instructions="$emit('update:deliveryInstructions', $event)"
    @update:delivery-fee-override="$emit('update:deliveryFeeOverride', $event)"
    @update:delivery-fee-override-input="$emit('update:deliveryFeeOverrideInput', $event)"
    @update:order-notes="$emit('update:orderNotes', $event)"
    @pick-saved-address="$emit('pickSavedAddress', $event)"
    @clear-address="$emit('clearAddress')"
    @restore-address="$emit('restoreAddress')"
    @open-schedule="scheduleSheetOpen = true"
  />

  <!-- QUANDO — a MESMA caixa que a tela de venda abre. O agendamento é decidido
       na abertura do atendimento; aqui ele é revisto, com as mesmas palavras. -->
  <PosScheduleModal
    v-if="salesMode !== 'counter'"
    :sales-mode="salesMode"
    v-model:open="scheduleSheetOpen"
    :today="scheduleToday"
    :delivery-date="deliveryDate"
    :fulfillment-type="fulfillmentConfirmed ? fulfillmentType : undefined"
    :delivery-date-effective="deliveryDateEffective"
    :delivery-time-slot="deliveryTimeSlot"
    :available-dates="scheduleAvailableDates"
    :windows="deliverySlots"
    :bottleneck-name="scheduleBottleneckName"
    :ready-at="scheduleReadyAt"
    :pending="deliverySlotsPending"
    :failed="scheduleFailed"
    :max-date="scheduleMaxDate"
    @update:delivery-date="$emit('update:deliveryDate', $event)"
    @update:delivery-time-slot="$emit('update:deliveryTimeSlot', $event)"
  />

  <!-- Cliente & fiscal — shared full-screen picker (showFiscal rides the receipt) -->
  <!-- O comprovante DESTA venda (impressa / e-mail / CPF na nota) mora na
       coluna "Nota e comprovante" acima; o modal cuida do cadastro e dos
       PADRÕES do cliente. Nada de comprovante viaja para ele. -->
  <!-- No saldo da encomenda o cliente já é o da encomenda: não há o que escolher. -->
  <PosCustomerModal
    v-if="!balance"
    v-model:open="customerSheetOpen"
    :customer-name="customerName"
    :customer-phone="customerPhone"
    :customer-tax-id="customerTaxId"
    :customer-email="customerEmail"
    :customer-lookup="customerLookup"
    :search-results="searchResults"
    :search-busy="searchBusy"
    :search-error="searchError"
    :lookup-busy="lookupBusy"
    :resolved-new="customerResolvedNew"
    :new-customer-prefs="newCustomerPrefs"
    :customer-decision="customerDecision"
    :customer-merge-busy="customerMergeBusy"
    :customer-release-busy="customerReleaseBusy"
    @update:customer-name="$emit('update:customerName', $event)"
    @update:customer-phone="$emit('update:customerPhone', $event)"
    @update:customer-tax-id="$emit('update:customerTaxId', $event)"
    @update:customer-email="$emit('update:customerEmail', $event)"
    @search="$emit('search', $event)"
    @select-result="onSelectResult"
    @clear="$emit('clearCustomer')"
    @resolve-customer="$emit('resolveCustomer', $event)"
    @decision-confirm="$emit('decisionConfirm', $event)"
    @decision-cancel="$emit('decisionCancel')"
    @decision-merge="$emit('decisionMerge', $event)"
    @decision-release="$emit('decisionRelease', $event)"
    @decision-pick="$emit('decisionPick', $event)"
    @apply-customer-favorite="$emit('applyCustomerFavorite')"
    @repeat-customer-last-order="$emit('repeatCustomerLastOrder')"
    @apply-preference="(key, value) => $emit('applyPreference', key, value)"
  />

  <!-- MODAL: MAQUININHA — o valor que o operador vai digitar no terminal.
       Um passo, um número, um botão. Existe porque entre a tela e a maquininha
       hoje não há fio nenhum: quem transporta o valor é a memória de quem está
       atendendo, e o erro só aparece no fechamento do dia. Não pergunta se deu
       certo — se a maquininha recusar, o operador fecha o diálogo e troca a
       forma; a venda ainda não foi registrada. -->
  <!-- MODAL: a cozinha da comanda (dono, 03/11/2026). O que já está lá, o que vai ao
       finalizar, e "Enviar agora" para adiantar enquanto o cliente paga. -->
  <NuxtModal
    v-model:open="kitchenOpen"
    title="Cozinha"
    :description="kitchenLine?.message"
    :ui="{ content: 'sm:max-w-md' }"
    data-checkout-kitchen-modal
  >
    <template #body>
      <div class="grid gap-4 text-sm">
        <section v-if="firedKitchen.length" class="grid gap-1.5">
          <h3 class="flex items-center gap-2 font-semibold text-highlighted">
            <Icon name="lucide:flame" class="size-4 text-primary" aria-hidden="true" />Já na cozinha
          </h3>
          <ul class="grid gap-1 ps-6 text-muted">
            <li v-for="item in firedKitchen" :key="item.line_id">{{ lineQtyLabel(item) }} {{ item.name }}</li>
          </ul>
        </section>
        <section v-if="pendingKitchen.length" class="grid gap-1.5" data-checkout-kitchen-pending>
          <h3 class="font-semibold text-highlighted">Vai ao validar</h3>
          <ul class="grid gap-1 ps-6 text-muted">
            <li v-for="item in pendingKitchen" :key="item.line_id">{{ lineQtyLabel(item) }} {{ item.name }}</li>
          </ul>
        </section>
      </div>
    </template>
    <template #footer>
      <div class="flex w-full flex-col gap-2">
        <NuxtButton
          size="xl"
          block
          color="primary"
          icon="i-lucide-chef-hat"
          :label="`Enviar agora (${unfiredCount(pendingKitchen)})`"
          data-checkout-fire-now
          @click="emit('fireNow'); kitchenOpen = false"
        />
        <NuxtButton block color="neutral" variant="ghost" label="Fechar" @click="kitchenOpen = false" />
      </div>
    </template>
  </NuxtModal>

  <!-- MODAL: as ressalvas de item. A venda vale; é para conferir o cadastro depois. -->
  <NuxtModal
    v-model:open="remarksOpen"
    :title="remarks.length === 1 ? 'Ressalva nos itens' : 'Ressalvas nos itens'"
    description="A venda vale. Confira o cadastro ou o estoque depois."
    :ui="{ content: 'sm:max-w-md' }"
    data-checkout-remarks-modal
  >
    <template #body>
      <ul class="grid gap-3 text-sm" data-checkout-remarks-list>
        <li v-for="(remark, index) in remarks" :key="index" class="flex items-start gap-2">
          <Icon name="lucide:triangle-alert" class="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          <span>{{ remark.message }}</span>
        </li>
      </ul>
    </template>
    <template #footer>
      <NuxtButton block color="neutral" variant="outline" label="Fechar" @click="remarksOpen = false" />
    </template>
  </NuxtModal>

  <NuxtModal
    v-model:open="machineConfirmOpen"
    :title="confirmView.title"
    :description="confirmView.description"
    :ui="{ content: 'sm:max-w-sm' }"
    data-pos-machine-confirm
  >
    <template #body>
      <div class="grid gap-2">
        <!-- As DUAS coisas que o operador vai reproduzir na maquininha têm o
             mesmo peso: a função (crédito ou débito — teclas diferentes, prazos
             e taxas diferentes) e o valor. A forma vem primeiro, em pastilha
             cheia: é a primeira escolha no teclado do terminal, e a única que a
             maquininha não perdoa em silêncio. Selo com maiúscula só na
             primeira letra (dono, 16/11/2026) e a grafia da casa: "Pix",
             "Crédito", "Débito", nunca em caixa alta. -->
        <div
          v-for="(line, idx) in confirmTenders"
          :key="`${line.method}-${idx}`"
          class="grid justify-items-center gap-3 rounded-md border border-primary/30 bg-primary/5 px-4 py-7"
        >
          <p class="flex items-center gap-2 rounded-full bg-primary px-4 py-1.5 text-base font-bold text-primary-foreground" data-pos-confirm-method>
            <Icon :name="line.icon" class="size-5 shrink-0" />
            {{ line.label }}
          </p>
          <p class="text-5xl font-bold tabular-nums tracking-tight text-primary">{{ line.amountDisplay }}</p>
        </div>
      </div>
    </template>
    <template #footer>
      <div class="flex w-full flex-col gap-2">
        <NuxtButton size="xl" block color="primary" :label="confirmView.cta" data-pos-machine-charged @click="onMachineConfirmed" />
        <NuxtButton block color="neutral" variant="ghost" label="Voltar" @click="machineConfirmOpen = false" />
      </div>
    </template>
  </NuxtModal>

  <!-- MODAL: Dividir conta — o irmão do de Desconto, e de propósito.
       Era um trilho de cinco botões preso na coluna: ocupava altura fixa em
       TODA venda para uma pergunta que quase nunca se faz, e não tinha onde
       dizer quanto cada parte fica. Como modal, o botão guarda o estado no
       badge e o modal guarda a explicação.
       Escolher o número JÁ É a decisão inteira — por isso o toque fecha o
       modal, sem "Concluir". Só o desfazer fica, porque desfazer com partes já
       lançadas merece uma frase antes. -->
  <NuxtModal
    v-model:open="splitSheetOpen"
    title="Dividir conta"
    description="Em quantas pessoas? Digite o número ou toque. Cada forma de pagamento lançada depois cobra uma parte já calculada; os centavos fecham sozinhos."
    :content="{ ...({ onKeydown: onSplitKeydown } as object) }"
    :ui="{ content: 'sm:max-w-md' }"
    data-pos-split-modal
  >
    <template #body>
      <div class="grid gap-4">
        <p
          v-if="hasLinkTender"
          class="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 p-3 text-sm text-warning"
        >
          <Icon name="lucide:triangle-alert" class="mt-0.5 size-4 shrink-0" />
          <span>O link de pagamento cobra a venda inteira. Remova a linha do link para dividir.</span>
        </p>
        <div class="grid grid-cols-5 gap-1.5" role="group" aria-label="Em quantas pessoas">
          <!-- Cada preset mostra QUANTO FICA CADA PARTE. Sem isso o operador
               escolhe o número e só descobre o valor ao lançar a primeira
               forma — com o cliente já perguntando "quanto deu o meu?". -->
          <NuxtButton
            v-for="n in SPLIT_PRESETS"
            :key="n"
            type="button"
            color="neutral" variant="outline"
            class="h-auto min-h-14 flex-col gap-0.5 p-1 tabular-nums"
            :class="splitCount === n ? 'border-primary bg-primary/5' : ''"
            :disabled="hasLinkTender"
            :aria-pressed="splitCount === n"
            :aria-label="review ? `Dividir em ${n} pessoas, ${splitShareLabel(n)}` : `Dividir em ${n} pessoas`"
            @click="$emit('setSplitCount', n); splitSheetOpen = false"
          >
            <span class="text-lg font-semibold leading-none">{{ n }}</span>
            <span class="text-center text-xs font-normal leading-tight whitespace-normal text-muted-foreground">{{ splitShareLabel(n) }}</span>
          </NuxtButton>
        </div>
      </div>
    </template>
    <template v-if="splitNote || splitActive" #footer>
      <div class="flex w-full flex-col gap-2">
        <p v-if="splitNote" class="text-center text-sm text-muted-foreground">{{ splitNote }}</p>
        <template v-if="splitActive">
          <NuxtButton block color="neutral" variant="outline" @click="$emit('setSplitCount', 0); splitSheetOpen = false">
            Não dividir
            <OperatorKbd aria-hidden="true">1</OperatorKbd>
          </NuxtButton>
          <p v-if="splitInProgress" class="text-center text-xs text-muted-foreground">
            As partes já lançadas continuam na conta. Para recomeçar, remova cada linha de pagamento.
          </p>
        </template>
      </div>
    </template>
  </NuxtModal>

  <!-- MODAL: Desconto -->
  <!-- "backend" era a única palavra de implementação em toda a copy do PDV. E o
       diálogo fechava sem dizer o número que o operador vai falar em voz alta: ele
       aplicava 15% e só descobria o total depois. -->
  <NuxtModal
    v-model:open="discountSheetOpen"
    title="Desconto"
    description="Escolha o tipo, o valor e o motivo."
    :ui="{ content: 'sm:max-w-md' }"
    data-pos-discount-modal
  >
    <template #body>
      <div class="grid gap-4">
        <div class="grid grid-cols-2 gap-2">
            <NuxtButton
              v-for="option in discountTypes"
              :key="option.ref"
              color="neutral" variant="outline"
              :class="discountType === option.ref ? 'border-primary bg-primary/5' : ''"
              @click="$emit('update:discountType', option.ref === 'fixed' ? 'fixed' : 'percent')"
            >
              {{ option.label }}
            </NuxtButton>
          </div>
          <label class="grid gap-1 text-xs">
            <span class="font-medium text-muted-foreground">{{ discountType === "fixed" ? "Valor (R$)" : "Percentual (%)" }}</span>
            <UiInput :model-value="discountValue" inputmode="decimal" placeholder="0" @update:model-value="$emit('update:discountValue', String($event || ''))" />
          </label>
          <div v-if="discountReasons.length" class="flex flex-wrap gap-2">
            <NuxtButton
              v-for="reason in discountReasons"
              :key="reason.ref"
              color="neutral" variant="outline"
              size="md"
              :class="discountReason === reason.ref ? 'border-primary bg-primary/5' : ''"
              @click="$emit('update:discountReason', reason.ref)"
            >
              {{ reason.label }}
            </NuxtButton>
          </div>
        </div>
    </template>
    <template #footer>
      <div class="flex w-full flex-col gap-2">
        <p v-if="review" class="text-center text-sm text-muted-foreground">
          Fica <strong class="font-semibold tabular-nums text-foreground">{{ review.total_display }}</strong>
        </p>
        <NuxtButton block color="primary" label="Voltar ao pagamento" @click="discountSheetOpen = false" />
      </div>
    </template>
  </NuxtModal>

  <!-- MODAL: Cupom -->
  <NuxtModal
    v-model:open="couponSheetOpen"
    title="Cupom"
    description="Digite o código que o cliente trouxe."
    :ui="{ content: 'sm:max-w-md' }"
    data-pos-coupon-modal
  >
    <template #body>
      <form class="grid gap-3" data-pos-coupon-form @submit.prevent="submitCoupon">
        <label class="grid gap-1 text-xs">
          <span class="font-medium text-muted-foreground">Código do cupom</span>
          <UiInput v-model="couponDraft" data-pos-coupon-input aria-label="Código do cupom" autocomplete="off" autocapitalize="characters" spellcheck="false" placeholder="Ex.: NATAL10" />
        </label>
        <p v-if="couponRefusal" class="text-sm text-destructive" role="alert" data-pos-coupon-modal-refusal>{{ couponRefusal }}</p>
        <p v-else-if="couponApplied && review?.coupon" class="text-sm text-muted-foreground" aria-live="polite">
          <template v-if="review.coupon.discount_q > 0">
            Cupom {{ review.coupon.code }} tirou <strong class="font-semibold tabular-nums text-foreground">{{ review.coupon.discount_display }}</strong>, já no preço dos itens.
          </template>
          <template v-else>Cupom {{ review.coupon.code }} aplicado, sem desconto nesta venda. O motivo está no aviso da venda.</template>
        </p>
        <div class="grid grid-cols-2 gap-2">
          <NuxtButton type="submit" color="primary" block :disabled="!couponDraft.trim()" label="Aplicar" />
          <NuxtButton color="neutral" variant="outline" block :disabled="!couponApplied && !couponRefusal" label="Tirar o cupom" @click="removeCouponFromSale" />
        </div>
      </form>
    </template>
    <template #footer>
      <div class="flex w-full flex-col gap-2">
        <p v-if="review" class="text-center text-sm text-muted-foreground">
          Fica <strong class="font-semibold tabular-nums text-foreground">{{ review.total_display }}</strong>
        </p>
        <NuxtButton block color="primary" variant="outline" label="Voltar ao pagamento" @click="couponSheetOpen = false" />
      </div>
    </template>
  </NuxtModal>

  <!-- AUTORIZAÇÃO DO GERENTE -->
  <OperatorManagerAuth
    v-model:open="managerAuthOpen"
    action="sale_approval"
    :threshold-q="managerThresholdQ"
    :discount-q="manualDiscountQ"
    :reasons="review?.approval_reasons || []"
    :house-account-limit="review?.house_account_limit"
    :operator-name="operatorName || ''"
    :managers="managers"
    :busy="loading || managerCheckBusy"
    :error="managerApprovalError"
    @authorize="onManagerAuthorize"
    @authorize-badge="onManagerBadge"
  >
    <!-- Encomenda acima do plano: o gerente vê os dois números de cada linha
         ANTES de assinar (D-041). O carimbo vale só para eles. -->
    <template v-if="overPlanLines.length" #context>
      <div class="grid gap-1 rounded-md border border-warning/50 bg-warning/10 px-3 py-2" data-over-plan-context>
        <p class="text-sm font-semibold text-foreground">A encomenda passa do plano</p>
        <p
          v-for="line in overPlanLines"
          :key="line.sku"
          class="text-sm text-foreground tabular-nums"
          data-over-plan-line
        >
          {{ overPlanSummary([line]) }}
        </p>
      </div>
      <NuxtInput
        v-model="overPlanNote"
        placeholder="Motivo para passar do plano (opcional)"
        aria-label="Motivo para passar do plano (opcional)"
        autocomplete="off"
        maxlength="200"
        class="w-full"
        data-over-plan-note
      />
    </template>
  </OperatorManagerAuth>
</template>
