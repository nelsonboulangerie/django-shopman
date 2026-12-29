import { computed, reactive, ref } from "vue";
import { toast } from "vue-sonner";

import type { PosPaymentCollection } from "~/generated/posContract";
import type { POSPaymentTenderDraft } from "~/types/pos";
import {
  isPaymentCovered,
  paymentChangeQ as computeChangeQ,
  paymentRemainingQ as computeRemainingQ,
} from "~/presentation/payment";
import { divideInto, hasPaid, shareOut, splitHint, splitParts as computeParts, splitTurn, sumQ, type SplitPart } from "~/presentation/splitBill";
import { formatBRL } from "~/utils/posIntent";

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
  /** Quanto cada pessoa deve na conta dividida (vazia = sem divisão). A venda a guarda na comanda. */
  splitOwed?: () => number[];
}) {
  const ownSplit = reactive<number[]>([]);
  const splitOwed = options.splitOwed ?? (() => ownSplit);
  // A CONTA DIVIDIDA é uma lista de partes (`presentation/splitBill`): tudo lê dela; sem divisão, das linhas.
  const listParts = () => computeParts(splitOwed(), options.tenders());
  const splitParts = computed(listParts);
  const paymentTotalQ = computed(() => options.totalQ());
  const reads = <T>(fromParts: (parts: SplitPart[]) => T, fromLines: (lines: POSPaymentTenderDraft[], totalQ: number) => T) =>
    computed(() => (splitParts.value.length ? fromParts(splitParts.value) : fromLines(options.tenders(), paymentTotalQ.value)));
  const paymentRemainingQ = reads((parts) => sumQ(parts.map((part) => part.missingQ)), computeRemainingQ);
  const paymentChangeQ = reads((parts) => sumQ(parts.map((part) => part.changeQ)), computeChangeQ);
  const paymentCovered = reads((parts) => options.tenders().length > 0 && splitTurn(parts) < 0, isPaymentCovered);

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

  // DIVIDIR A CONTA: "somos três, cada um paga o seu".
  //
  // Cada forma lançada é da pessoa da vez, e nasce do tamanho do que ela ainda deve. Enquanto a
  // parte não fecha (nota menor), a próxima forma completa a mesma pessoa; fechou, a vez passa.
  const splitCount = computed(() => splitParts.value.length);
  const splitPaidCount = computed(() => splitParts.value.filter((part) => part.missingQ === 0).length);
  const splitNextShareQ = computed(() => splitParts.value.find((part) => part.missingQ > 0)?.missingQ ?? Math.max(0, paymentRemainingQ.value));
  // A parte de cada pessoa é fração do total: sem total confirmado, não há parte.
  const splitNote = computed(() => (options.totalStatus() === "confirmed" ? splitHint(splitParts.value) : ""));

  function setSplitOwed(owed: number[]) {
    splitOwed().splice(0, splitOwed().length, ...owed);
  }
  /** Refaz as partes de quem não está em `keeps`; por padrão, quem já pagou fica como está. */
  function redivide(keeps: Parameters<typeof shareOut>[2] = hasPaid) {
    const parts = listParts();
    if (parts.length) setSplitOwed(shareOut(options.totalQ(), parts, keeps));
  }
  function setSplitCount(count: number) {
    // Tocar de novo no mesmo número DESLIGA. Um botão que só liga obriga o
    // operador a caçar um "cancelar" quando o cliente muda de ideia — e mudar de
    // ideia sobre dividir a conta é rotina.
    if (count <= 1 || splitOwed().length === count) {
      resetSplit();
      return;
    }
    const tenders = options.tenders();
    const plan = divideInto(count, splitOwed(), tenders, options.totalQ());
    if (!plan) {
      toast.info(`Já há pagamento de ${count} pessoas ou mais. Para dividir em ${count}, remova um pagamento.`);
      return;
    }
    tenders.forEach((tender, index) => { tender._part = plan.partOf[index]; });
    if (plan.draft) tenders[0]!.amount_q = plan.owed[0]!;
    setSplitOwed(plan.owed);
    tenderEntry.value = null;
  }
  function resetSplit() {
    setSplitOwed([]);
    for (const tender of options.tenders()) delete tender._part;
  }
  /** O total da conta mudou: quem já pagou fica como está, os outros se recalculam, e a tela diz. */
  function settleSplitTotal() {
    const owed = splitOwed();
    if (!owed.length || options.totalStatus() !== "confirmed" || sumQ(owed) === options.totalQ()) return;
    redivide();
    if (!options.tenders().length) return;
    const parts = listParts();
    const next = splitTurn(parts) < 0 ? "Todos já pagaram. Confira o troco antes de validar." : `Quem já pagou fica como está. ${splitHint(parts)}.`;
    toast.info(`A conta dividida mudou para ${formatBRL(options.totalQ())}.`, { description: next });
  }
  /** Digitar diz quanto a pessoa PAGA ("esse paga R$ 6,00, o resto divide"): é a parte dela, e os que
   *  faltam dividem o resto. Sem ninguém mais a pagar, a parte não encolhe: o que falta é dela. */
  function setPaid(tender: POSPaymentTenderDraft, amountQ: number) {
    tender._virgin = false;
    tender.amount_q = amountQ;
    const own = tender._part;
    if (own === undefined || !splitOwed().length) return;
    const parts = listParts();
    const others = parts.filter((_, index) => index !== own);
    const declared = parts[own]!.paidQ > 0 && others.some((part) => !hasPaid(part));
    if (declared) {
      const roomQ = options.totalQ() - sumQ(others.filter(hasPaid).map((part) => part.owedQ));
      splitOwed()[own] = Math.min(parts[own]!.paidQ, roomQ);
    }
    redivide((part, index) => (index === own ? declared : hasPaid(part)));
  }

  function addTender(method: string) {
    // A linha nasce do tamanho do total: sem total confirmado, ela nasceria do
    // interino e ninguém a redimensionaria depois. A tela já trava os botões;
    // esta é a mesma porta para qualquer outro caminho (tecla, folha da mesa).
    if (options.totalStatus() !== "confirmed") {
      toast.info(options.totalPendingMessage());
      return;
    }
    const parts = listParts();
    const turn = splitTurn(parts);
    const amountQ = parts.length ? parts[turn]?.missingQ ?? 0 : Math.max(0, paymentRemainingQ.value);
    if (amountQ <= 0) {
      // Tocar num método com o total já coberto era silêncio absoluto — o
      // operador tocava de novo achando que o botão quebrou. Diz o porquê e o
      // próximo passo.
      toast.info("Total já coberto. Remova uma forma para trocar.");
      return;
    }
    const tenders = options.tenders();
    tenders.push({ method, amount_q: amountQ, collection: options.collection(), _virgin: true, ...(parts.length ? { _part: turn } : {}) });
    selectedTenderIndex.value = tenders.length - 1;
    tenderEntry.value = null;
  }

  // A cash bill with no tender yet opens a cash line at that bill's value — the
  // operator already started counting, so it's NOT virgin (next bill accumulates).
  function addCashTender(amountQ: number) {
    if (!amountQ || amountQ <= 0) return;
    const tenders = options.tenders();
    const parts = listParts();
    const owner = parts.length ? { _part: splitTurn(parts) < 0 ? parts.length - 1 : splitTurn(parts) } : {};
    tenders.push({ method: "cash", amount_q: amountQ, collection: options.collection(), _virgin: false, ...owner });
    selectedTenderIndex.value = tenders.length - 1;
    tenderEntry.value = null;
  }

  function removeTender(index: number) {
    const tenders = options.tenders();
    tenders.splice(index, 1);
    redivide();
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
    // Na conta dividida, a nota não muda a parte de ninguém: maior, é troco; menor, falta. E a
    // nota logo depois do valor digitado paga aquele valor ("ela paga R$ 6,00", e dá R$ 10,00).
    const divided = splitOwed().length > 0;
    const base = tender._virgin || (divided && tenderEntry.value !== null) ? 0 : tender.amount_q;
    const amountQ = Math.min(99_999_999, base + cents);
    if (divided && tender.method !== "cash") setPaid(tender, amountQ);
    else Object.assign(tender, { amount_q: amountQ, _virgin: false });
    tenderEntry.value = null;
  }

  function exactShareQ(tender: POSPaymentTenderDraft): number {
    tender.amount_q = 0;
    redivide((part, index) => index !== tender._part && hasPaid(part));
    return listParts()[tender._part ?? 0]!.missingQ;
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
    const others = tenders.reduce(
      (sum, line, idx) => (idx === selectedTenderIndex.value ? sum : sum + line.amount_q),
      0,
    );
    tender.amount_q = splitOwed().length ? exactShareQ(tender) : Math.max(0, paymentTotalQ.value - others);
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
    settleSplitTotal,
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
