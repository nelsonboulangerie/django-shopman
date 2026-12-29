import { computed, ref } from "vue";
import { toast } from "vue-sonner";

import type { PosPaymentCollection } from "~/generated/posContract";
import type { POSPaymentTenderDraft } from "~/types/pos";
import {
  isPaymentCovered,
  paymentChangeQ as computeChangeQ,
  paymentRemainingQ as computeRemainingQ,
} from "~/presentation/payment";
import { divideInto, dueQ, paidShares, shareOut, splitHint, splitParts as computeParts, splitTurn, sumQ } from "~/presentation/splitBill";

/**
 * AS LINHAS DE PAGAMENTO — o instrumento da tela de Pagamento, num lugar só.
 *
 * Gesto de dinheiro tem UMA tela (dono, 16/11/2026): a venda e o "Receber e
 * entregar" da encomenda usam o mesmo `PosPaymentWorkspace`, e por isso o mesmo
 * estado por trás dele. As formas lançadas, o teclado, as cédulas, o Exato e a
 * divisão da conta moram aqui; quem usa (`usePosSale`, `PosPreorderBalancePayment`)
 * diz só qual é o total, se ele já é o do servidor e onde o dinheiro é recebido.
 *
 * Pagamento por injeção (estilo Odoo): o operador lança linhas em qualquer forma;
 * o método é derivado (não existe "misto" para escolher). Validar só libera
 * quando a soma cobre o total.
 */
export function usePosTenders(options: {
  /** As linhas. Getter porque quem usa pode TROCAR o array (`cart.paymentTenders = []`). */
  tenders: () => POSPaymentTenderDraft[];
  /** O total que a conta usa (pode ser o interino: ver `totalStatus`). */
  totalQ: () => number;
  /** De quem é o total agora. Sem `confirmed`, nenhuma linha nasce do tamanho dele. */
  totalStatus: () => "confirmed" | "calculating" | "failed";
  /** O que dizer quando o operador toca numa forma antes de o total chegar. */
  totalPendingMessage: () => string;
  /** Onde o dinheiro é recebido: cada linha nasce com ele. */
  collection: () => PosPaymentCollection;
}) {
  const paymentTotalQ = computed(() => options.totalQ());
  // A CONTA DIVIDIDA (`presentation/splitBill`): guarda-se quantas pessoas, e as partes se calculam a cada leitura.
  const splitCount = ref(0);
  const splitParts = computed(() => (splitCount.value ? computeParts(shareOut(paymentTotalQ.value, splitCount.value, options.tenders()), options.tenders()) : []));
  const paymentRemainingQ = computed(() => (splitCount.value ? sumQ(splitParts.value.map((part) => part.missingQ)) : computeRemainingQ(options.tenders(), paymentTotalQ.value)));
  const paymentChangeQ = computed(() => (splitCount.value ? sumQ(splitParts.value.map((part) => part.changeQ)) : computeChangeQ(options.tenders(), paymentTotalQ.value)));
  const paymentCovered = computed(() => (splitCount.value ? options.tenders().length > 0 && splitTurn(splitParts.value) < 0 : isPaymentCovered(options.tenders(), paymentTotalQ.value)));

  // Odoo-style payment: tapping a method adds a tender for the remaining due
  // (the first one = the total). The numpad then edits the SELECTED line.
  const selectedTenderIndex = ref(-1);
  // In-progress decimal entry (Odoo): digits build the integer REAIS first, the
  // comma switches to centavos (max 2 places). So "2","5" → R$25,00 and only
  // "2","5",",","5" → R$25,50 — far less error-prone than cents-first (where 25
  // would mean R$0,25). null = no keyed entry yet; the first digit/comma starts a
  // fresh entry (so it replaces the shown amount, then appends).
  const tenderEntry = ref<string | null>(null);
  function entryToQ(entry: string): number {
    const n = Number.parseFloat((entry || "0").replace(",", "."));
    if (!Number.isFinite(n) || n < 0) return 0;
    return Math.min(99_999_999, Math.round(n * 100));
  }
  // Virginity is PER-TENDER (the `_virgin` flag on the tender), NOT global: a
  // tender is virgin while its amount is still the untouched system auto-fill.
  // The first cédula on a virgin tender REPLACES it (the operator starts counting
  // the cash handed over); thereafter cédulas ACCUMULATE. Crucially, just
  // SELECTING a tender (tapping its line) must NOT change its virginity — only
  // editing the amount does. (`_virgin` is internal; stripped before the intent.)
  const selectedTender = () => options.tenders()[selectedTenderIndex.value];

  // DIVIDIR A CONTA — "somos três, cada um paga o seu".
  //
  // A divisão não cria três linhas de uma vez: ela muda o tamanho da PRÓXIMA.
  // Com "3 pessoas" ligado, tocar em Dinheiro lança um terço, tocar em Cartão
  // lança o segundo, e o terceiro fecha a conta. É o fluxo do Odoo (parcial
  // sucessivo) com a aritmética feita pela máquina — e compõe com tudo que já
  // existe: cada pessoa escolhe a SUA forma, o teclado edita qualquer linha, e
  // "Exato" continua fechando o resto.
  const splitPaidCount = computed(() => splitParts.value.filter((part) => part.missingQ === 0).length);
  const splitNextShareQ = computed(() => (splitCount.value ? splitParts.value[splitTurn(splitParts.value)]?.missingQ ?? 0 : Math.max(0, paymentRemainingQ.value)));
  // A parte de cada pessoa é fração do total: sem total confirmado, não há parte.
  const splitNote = computed(() => (options.totalStatus() === "confirmed" ? splitHint(splitParts.value) : ""));
  /** Quem acabou de cobrir a parte, pagou: a linha guarda quanto era. */
  function notePaid() {
    if (!splitCount.value || options.totalStatus() !== "confirmed") return;
    const shares = paidShares(paymentTotalQ.value, splitCount.value, options.tenders());
    options.tenders().forEach((tender, index) => { tender._shareQ = shares[index]; });
  }
  function setSplitCount(count: number) {
    // Tocar de novo no mesmo número DESLIGA. Um botão que só liga obriga o
    // operador a caçar um "cancelar" quando o cliente muda de ideia — e mudar de
    // ideia sobre dividir a conta é rotina.
    if (count <= 1 || splitCount.value === count) return resetSplit();
    const plan = divideInto(count, options.tenders(), options.totalQ());
    if (!plan) return void toast.info(`Já há pagamento de mais de ${count} pessoas. Para dividir em ${count}, remova um pagamento.`);
    options.tenders().forEach((tender, index) => { Object.assign(tender, { _part: plan.partOf[index], _shareQ: undefined }); });
    if (plan.draft) options.tenders()[0]!.amount_q = plan.owed[0]!;
    splitCount.value = count;
    typing = tenderEntry.value = null;
    notePaid();
  }
  /** Sem divisão. As linhas ficam, e lembram de quem são: dividir de novo devolve as partes. */
  function resetSplit() {
    splitCount.value = 0;
  }
  const turnOwner = () => (splitCount.value ? { _part: Math.max(0, splitTurn(splitParts.value)) } : {}); // a linha nasce da pessoa da vez
  /** Enquanto se digita, a parte é a de antes de digitar: o número do meio do caminho (500, para 50) não é parte de ninguém. */
  let typing: { tender: POSPaymentTenderDraft; shareQ?: number } | null = null;
  function shareBeforeTyping(tender: POSPaymentTenderDraft) {
    if (typing?.tender !== tender) typing = { tender, shareQ: tender._shareQ };
    for (const line of options.tenders()) if (line._part === tender._part) line._shareQ = typing.shareQ;
  }
  /** O que a pessoa entregou. Nota maior é troco dela e não muda a parte de ninguém. */
  function setPaid(tender: POSPaymentTenderDraft, amountQ: number) {
    shareBeforeTyping(tender);
    tender._virgin = false;
    tender.amount_q = amountQ;
    notePaid();
  }

  function addTender(method: string) {
    // A linha nasce do tamanho do total: sem total confirmado, ela nasceria do
    // interino e ninguém a redimensionaria depois. A tela já trava os botões;
    // esta é a mesma porta para qualquer outro caminho (tecla, folha da mesa).
    if (options.totalStatus() !== "confirmed") {
      toast.info(options.totalPendingMessage());
      return;
    }
    const amountQ = Math.max(0, splitNextShareQ.value);
    if (amountQ <= 0) {
      // Tocar num método com o total já coberto era silêncio absoluto — o
      // operador tocava de novo achando que o botão quebrou. Diz o porquê e o
      // próximo passo.
      toast.info("Total já coberto. Remova uma forma para trocar.");
      return;
    }
    const tenders = options.tenders();
    tenders.push({ method, amount_q: amountQ, collection: options.collection(), _virgin: true, ...turnOwner() });
    notePaid();
    selectedTenderIndex.value = tenders.length - 1;
    tenderEntry.value = null;
  }

  // A cash bill with no tender yet opens a cash line at that bill's value — the
  // operator already started counting, so it's NOT virgin (next bill accumulates).
  function addCashTender(amountQ: number) {
    if (!amountQ || amountQ <= 0) return;
    const tenders = options.tenders();
    tenders.push({ method: "cash", amount_q: amountQ, collection: options.collection(), _virgin: false, ...turnOwner() });
    notePaid();
    selectedTenderIndex.value = tenders.length - 1;
    tenderEntry.value = null;
  }

  function removeTender(index: number) {
    const tenders = options.tenders();
    tenders.splice(index, 1);
    notePaid();
    if (selectedTenderIndex.value >= tenders.length) {
      selectedTenderIndex.value = tenders.length - 1;
    }
    tenderEntry.value = null;
  }

  /** Nenhuma linha selecionada, nenhum valor sendo digitado (a conta recomeça). */
  function clearSelection() {
    selectedTenderIndex.value = -1;
    tenderEntry.value = null;
  }

  /**
   * O gesto "Recebi o Pix" da venda mista (P1-7): o operador conferiu que o Pix
   * entrou. Marca as linhas de Pix logo antes de validar; o servidor recusa o
   * Pix misto sem a marca (`pix_mixed_unconfirmed`) e carimba quem e quando.
   */
  function confirmPixTenders() {
    for (const tender of options.tenders()) {
      if (tender.method === "pix") tender.pix_confirmed = true;
    }
  }

  function selectTender(index: number) {
    selectedTenderIndex.value = index;
    typing = null;
    tenderEntry.value = null; // typing on it starts fresh; its _virgin is untouched
  }

  // A digit grows the decimal entry (reais first; ≤2 places after the comma).
  function tenderDigit(digit: string) {
    const tender = selectedTender();
    if (!tender) return;
    let entry = tenderEntry.value ?? "";
    if (entry.includes(",")) {
      if ((entry.split(",")[1] ?? "").length >= 2) return; // centavos full
    } else if (entry.replace(/^0+/, "").length >= 7) {
      return; // keep the integer part sane
    }
    entry += digit;
    tenderEntry.value = entry;
    setPaid(tender, entryToQ(entry));
  }
  // The comma key (USD would be a dot): switch to centavos.
  function tenderComma() {
    const tender = selectedTender();
    if (!tender) return;
    let entry = tenderEntry.value ?? "";
    if (entry === "") entry = "0";
    if (!entry.includes(",")) entry += ",";
    tenderEntry.value = entry;
    setPaid(tender, entryToQ(entry));
  }
  function tenderBackspace() {
    const tender = selectedTender();
    if (!tender) return;
    // First backspace over an auto amount clears it (Odoo), then trims the entry.
    const entry = (tenderEntry.value ?? "").slice(0, -1);
    tenderEntry.value = entry;
    setPaid(tender, entryToQ(entry));
  }
  function tenderClear() {
    const tender = selectedTender();
    if (!tender) return;
    tenderEntry.value = "";
    setPaid(tender, 0);
  }
  // A cédula tap reflects a note the customer handed over. On a VIRGIN tender the
  // first tap REPLACES the auto value (start counting the cash handed: total
  // R$66,30 → +R$50 = R$50,00, restante; +R$50 = R$100,00, troco R$33,70).
  // Thereafter it ACCUMULATES. No tender yet → opens a cash line at that note.
  function tenderAdd(cents: number) {
    if (!cents) return;
    const tender = selectedTender();
    if (!tender) {
      addCashTender(cents);
      return;
    }
    setPaid(tender, Math.min(99_999_999, (tender._virgin ? 0 : tender.amount_q) + cents));
    tenderEntry.value = null;
  }

  // "Exato": set the selected tender to settle exactly what the OTHER tenders
  // still leave owed (so the sale is covered, change zero). Snaps a split line
  // back to the remainder after typing a partial amount.
  function tenderExact() {
    const tenders = options.tenders();
    const tender = tenders[selectedTenderIndex.value];
    if (!tender) return;
    if (options.totalStatus() !== "confirmed") {
      toast.info(options.totalPendingMessage());
      return;
    }
    // Na conta dividida, a parte da pessoa (a de antes de digitar), menos o que ela já deu em outras linhas.
    const others = tenders.reduce((sum, line) => (line === tender || (splitCount.value && line._part !== tender._part) ? sum : sum + line.amount_q), 0);
    shareBeforeTyping(tender);
    setPaid(tender, Math.max(0, (splitCount.value ? dueQ(paymentTotalQ.value, splitCount.value, tenders, tender._part ?? 0) : paymentTotalQ.value) - others));
    tender._virgin = true; // a system value again: a following cédula replaces it
    tenderEntry.value = null;
  }

  // The method of the line the instrument (numpad/cédulas) is editing, or "" when
  // none is selected — drives whether the cash cédulas are offered.
  const selectedTenderMethod = computed(
    () => options.tenders()[selectedTenderIndex.value]?.method || "",
  );

  return {
    paymentTotalQ,
    paymentRemainingQ,
    paymentChangeQ,
    paymentCovered,
    selectedTenderIndex,
    selectedTenderMethod,
    splitParts,
    splitCount,
    splitPaidCount,
    splitNextShareQ,
    splitNote,
    setSplitCount,
    resetSplit,
    addTender,
    addCashTender,
    removeTender,
    clearSelection,
    confirmPixTenders,
    selectTender,
    tenderDigit,
    tenderComma,
    tenderBackspace,
    tenderClear,
    tenderAdd,
    tenderExact,
  };
}
