import type { ComputedRef } from "vue";
import { toast } from "vue-sonner";

import type { PrintOutcome } from "~/composables/useCounterAgent";
import type { Action, POSCashManagementCapability, POSProjection } from "~/types/pos";
import { announcePaper, paperNoticeId, paperToastId } from "~/composables/usePosDanfePrint";
import {
  cashMovementDoneMessage, cashReceiptSays, changeServedMessage, noncashCountBody, requiresOpenShiftForSale, type NoncashCount,
} from "~/presentation/cash";
import { paperSentNotice } from "~/presentation/saleResult";
import { createCashGestureKeys } from "~/utils/cashGestureKey";
import { actionHref } from "~/utils/posIntent";
import { cashCloseBlockedByQueue } from "~/presentation/offlineSales";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";

/** As esperas entre as tentativas de levar o resultado do papel ao livro: três tentativas ao todo. */
const RECEIPT_RESULT_RETRY_MS = [1000, 3000];

/**
 * O resultado do papel a caminho do livro-caixa (#5652). É a verdade do reenvio: o aviso da
 * tela deriva dele, nunca de um toast. Ausente é `idle`.
 */
export type ReceiptLedgerState = "idle" | "sending" | "failed" | "done";
export interface ReceiptLedgerItem {
  state: ReceiptLedgerState;
  base: string;
  body: Record<string, unknown>;
  /** O aviso da última falha, com o gesto: nasce na falha e a tela só o exibe. */
  notice: { title: string; description: string };
  /** Já falhou uma vez: o envio que segue é o "Enviar de novo" do operador. */
  resend: boolean;
}

interface CashSessionDeps {
  pos: ComputedRef<POSProjection | null>;
  actions: ComputedRef<Action[]>;
  refresh: () => Promise<void>;
  // Genérico e com `method` porque o comprovante é LIDO antes de ser impresso:
  // o servidor compõe os bytes, a tela só relaia.
  action: {
    call: <T = unknown>(
      path: string,
      opts?: { method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; body?: Record<string, unknown> },
    ) => Promise<T>;
  };
}

/**
 * Write-side da SESSÃO de caixa (antesala): abrir/fechar turno, fechar turno
 * bloqueante e movimentos (sangria/suprimento). Vivia dentro do
 * usePosSale quando o caixa era um diálogo da tela de venda; com a antesala
 * (`/session`) a sessão tem tela própria e o write-side acompanha. Cada ação
 * devolve `true` no sucesso para a página decidir navegação (ex.: abrir caixa
 * → ir vender). O erro de um gesto com diálogo aberto mora DENTRO do diálogo
 * (`cashFailure`, ver `CashGesture`); os demais sobem como toast.
 */
/**
 * A autorização do gerente, pelas DUAS portas.
 *
 * `{username, pin}` ou `{badge}`: o servidor aceita as duas, resolve a mesma
 * pessoa, exige a mesma `cashman.adjust_shift` e grava a mesma assinatura em
 * `Entry.approved_by`. Um tipo só aqui evita que uma das chamadas aceite crachá
 * e a vizinha não — que é como o crachá acabou faltando na sangria.
 */
export interface ManagerApproval {
  username?: string;
  pin?: string;
  badge?: string;
}

/**
 * Os gestos de caixa cujo erro mora DENTRO do diálogo (ver `PosCashFailureNotice`).
 *
 * Todo gesto da antessala com diálogo próprio entra aqui. O pedido de troco, o
 * atendimento e o cancelamento dele, o acerto de conta na casa e a gaveta sem
 * venda ficaram fora do WP-E6 e seguiam com o toast atrás do véu (#2726).
 */
export type CashGesture =
  | "open_shift"
  | "movement"
  | "correct_float"
  | "close_shift"
  | "refund_cash"
  | "card_machine_refund"
  | "request_change"
  | "serve_change"
  | "cancel_change"
  | "settle_account"
  | "open_drawer";

export interface ShownFloat { shift: number; previous_q: number }
export interface RecordedFloatCorrection { previous_q: number; float_q: number; reason: string }

/** A falha do último gesto, com a frase inteira (causa e saída). */
export interface CashFailure {
  gesture: CashGesture;
  message: string;
  orderRef?: string; // o pedido da devolução ou do estorno: a recusa é dele, não do diálogo
  /**
   * Quando a saída não é repetir o gesto: enviar a fila de vendas sem conexão
   * ou abrir a lista dela (uma venda recusada pelo servidor). `review_amount`:
   * o valor mudou depois da tela, e repetir mandaria o valor velho; a saída é
   * conferir o valor novo, que a lista relida já mostra, e tocar o gesto dele.
   */
  resolution?: "send_offline_sales" | "review_offline_sales" | "review_amount";
}

/** A etiqueta do botão que resolve a falha, na mesma fonte para as duas telas. */
export function cashFailureActionLabel(failure: CashFailure | null): string {
  if (failure?.resolution === "send_offline_sales") return "Enviar as vendas";
  if (failure?.resolution === "review_offline_sales") return "Abrir vendas sem conexão";
  return "Tentar de novo";
}

export function cashFailureActionIcon(failure: CashFailure | null): string {
  if (failure?.resolution === "send_offline_sales") return "i-lucide-send";
  if (failure?.resolution === "review_offline_sales") return "i-lucide-list-checks";
  return "i-lucide-rotate-ccw";
}

export function usePosCashSession({ pos, actions, refresh, action }: CashSessionDeps) {
  const busy = ref(false);
  // O id do último lançamento (sangria/suprimento) aceito pelo servidor — é
  // dele que sai o comprovante: a linha do livro do turno (`cashman.Entry`).
  const lastEntryId = ref<number | null>(null);
  // O fundo que ficou no livro do turno. Com o caixa já aberto em outra tela, é o
  // de lá: o digitado aqui não entra, e a confirmação não pode repeti-lo.
  const recordedFloatQ = ref<number | null>(null);
  // A correção do fundo como o servidor a gravou: é ela que a tela confirma.
  const recordedCorrection = ref<RecordedFloatCorrection | null>(null);

  // Sangria e suprimento mexem no dinheiro da gaveta e não imprimem nada — por
  // isso o gancho "abrir ao imprimir" do driver nunca serviria aqui. Mesmo
  // caminho da venda em dinheiro: um só, para os quatro momentos.
  const drawer = useCounterAgent(pos);
  // O tablet não alcança o agente do Balcão: abre pelo relay do servidor, com a
  // mesma linha no livro-caixa (quem, de qual dispositivo, quando, por quê).
  const drawerOpening = useDrawerOpening({ pos, actions, action, drawer });

  const cashManagement = computed<POSCashManagementCapability | null>(
    () => pos.value?.checkout?.capabilities?.cash_management ?? null,
  );
  const movementKinds = computed<string[]>(
    () => cashManagement.value?.movement_kinds || ["sangria", "suprimento"],
  );
  // O bloqueio de venda sem turno é contrato da Projection (hoje sempre true);
  // o gate de redirect da antesala lê daqui em vez de assumir.
  const shiftRequiredForSale = computed(() => requiresOpenShiftForSale(cashManagement.value));

  // Desafio de gerente pendente numa retirada: a página abre o diálogo de PIN e
  // reenvia o mesmo movimento com a autorização. Vazio = nada pendente.
  const managerChallenge = ref<{ code: string; message: string } | null>(null);

  // ── A chave de replay do dinheiro ──────────────────────────────────────────
  //
  // ⚠️ As oito mutações de dinheiro do caixa não tinham trava nenhuma. O operador
  // lança uma sangria de R$ 200, a rede do salão oscila (é a mesma do kiosk e do
  // KDS), o botão não responde, ele toca de novo — e o livro-caixa aceita as duas
  // linhas. O livro é imutável de propósito, então o conserto não é apagar: é um
  // ajuste, com o gerente, no fechamento, com o dono perguntando por que faltam
  // R$ 200.
  //
  // A chave identifica ESTE GESTO, sem a assinatura do gerente: o reenvio com o
  // PIN, ou com outro gerente depois da rede cortada, é o MESMO lançamento. A
  // regra inteira mora em `utils/cashGestureKey.ts`.
  const chaves = createCashGestureKeys();
  // O aviso da tentativa que falhou. Quando a repetição dá certo (o servidor já
  // tinha gravado e devolve o mesmo lançamento), ele sai da tela: "não entrou no
  // livro-caixa" ao lado de "R$ 50,00 saiu da gaveta" seriam duas verdades.
  let failureToast: string | number | null = null;
  // A falha do gesto que tem diálogo aberto: o aviso mora no diálogo, não num toast
  // atrás do véu dele (auditoria da prévia do WP-E6).
  // Devolução e estorno: uma recusa por pedido. Os outros gestos têm um aviso só, o último.
  const cashFailures = ref<CashFailure[]>([]);
  const cashFailure = computed<CashFailure | null>({
    get: () => cashFailures.value.find((f) => f.gesture === cashFailures.value.at(-1)?.gesture) ?? null,
    set: (failure) => {
      dismissCashFailure(failure);
      cashFailures.value = [...cashFailures.value.filter((f) => f.orderRef), ...(failure ? [failure] : [])];
    },
  });
  function dismissCashFailure(failure: Pick<CashFailure, "gesture" | "orderRef"> | null = cashFailure.value) {
    cashFailures.value = cashFailures.value.filter((f) => f.gesture !== failure?.gesture || f.orderRef !== failure.orderRef);
  }

  async function run(
    path: string,
    body: Record<string, unknown>,
    causa: string,
    saida: string,
    gesture?: CashGesture,
    orderRef?: string,
  ): Promise<boolean> {
    if (busy.value) return false;
    busy.value = true;
    const comChave = { ...body, client_request_id: chaves.keyFor(path, body) };
    try {
      const resposta = await action.call<{ entry_id?: number; float_q?: number } & Partial<RecordedFloatCorrection>>(path, { body: comChave });
      lastEntryId.value = resposta?.entry_id ?? null;
      recordedFloatQ.value = resposta?.float_q ?? null;
      recordedCorrection.value = resposta?.previous_q == null ? null : (resposta as RecordedFloatCorrection);
      chaves.settled(); // gesto concluído: o próximo é outro lançamento
      if (failureToast != null) toast.dismiss(failureToast);
      failureToast = null;
      if (gesture) dismissCashFailure({ gesture, orderRef });
      await refresh();
      return true;
    } catch (error) {
      const code = httpErrorCode(error);
      if (code === "cash_close_pending") {
        // Apareceu pendurado depois da última leitura (WP-E11): relê a projeção
        // para a lista nova aparecer pelo nome, e o aviso diz o que conferir.
        await refresh();
      }
      // A correção do fundo já sai assinada: PIN errado nela é recusa como as outras.
      if (gesture !== "correct_float" && (code === "manager_approval_required" || code === "manager_approval_invalid")) {
        // Sem `saida` de propósito: aqui a saída É o diálogo de PIN que a página
        // abre em seguida. "Tente de novo" mandaria repetir o gesto que já está
        // na tela, e empurraria o operador para longe da assinatura que falta.
        managerChallenge.value = { code, message: httpErrorMessage(error, causa) };
        return false;
      }
      // A saída vive FORA do `httpErrorMessage`: ele substitui o fallback pelo
      // `detail` do servidor, então gesto escrito dentro da causa some exatamente
      // quando o servidor explica o que houve — que é quando ele mais importa.
      // O pendurado tem saída própria: a lista já está na tela, e repetir sem
      // conferir daria a mesma recusa.
      if (code === "cash_close_pending") saida = "Confira a lista na tela e confirme de novo: a contagem continua aqui.";
      // A encomenda mudou: o servidor já diz o valor de agora e o que fazer, e "o
      // estorno segue pendente" seria falso quando nada mais falta.
      const changed = code === "card_machine_refund_changed" || code === "cash_refund_changed";
      if (changed) saida = "";
      const message = `${httpErrorMessage(error, causa)} ${saida}`.trim();
      if (gesture) {
        // Um aviso só: o do diálogo. O toast não aparece por trás do véu.
        cashFailure.value = { gesture, message, ...(orderRef && { orderRef }), ...(changed && { resolution: "review_amount" }) };
        // Relê o valor de agora DEPOIS do aviso: a lista que zera fecha o
        // diálogo, a não ser que a falha dele já esteja na tela.
        if (changed) await refresh();
        return false;
      }
      if (failureToast != null) toast.dismiss(failureToast);
      failureToast = toast.error(message);
      return false;
    } finally {
      busy.value = false;
    }
  }

  function openCashShift(amount: string): Promise<boolean> {
    return run(
      actionHref(actions.value, "open_cash_shift", "/api/v1/backstage/pos/cash/open/"),
      { opening_amount: amount || "0", terminal_ref: pos.value?.terminal_ref || "" },
      "O caixa não abriu.",
      "O turno continua fechado. Tente de novo: repetir não abre dois turnos.",
      "open_shift",
    );
  }

  /** Corrige o fundo, em centavos; `shown` é o turno e o fundo que o gerente viu ao assinar. */
  function correctCashFloat(amount_q: number, reason: string, shown: ShownFloat, manager_approval: ManagerApproval): Promise<boolean> {
    return run(
      actionHref(actions.value, "correct_cash_float", "/api/v1/backstage/pos/cash/float-correction/"),
      { amount_q, reason, ...shown, manager_approval },
      "Não deu para saber se o fundo mudou. Confira o valor de agora antes de corrigir de novo.",
      "",
      "correct_float",
    );
  }

  // A fila de vendas sem conexão barra o fechamento (`blocks_close_when_offline_
  // queue_pending` do contrato): fechar o turno com venda que ainda não chegou
  // ao servidor deixaria essa venda sem turno onde entrar.
  const offlineSales = usePosOfflineSales();

  // Vendas sem conexão cobradas por um preço que o catálogo não explica: o
  // fechamento as lista, e o servidor só fecha o turno com o gerente
  // (`manager_approval_required`, o mesmo desafio da sangria).
  const offlineReviewSales = computed(
    () => pos.value?.cash_runtime?.offline_review_sales ?? [],
  );

  // O pendurado que o fechamento confere (WP-E11): comanda que foi à cozinha e
  // não foi paga, troco pedido e não atendido, devolução em dinheiro não feita.
  // Lido do servidor; o fechamento devolve as chaves do que esta tela mostrou, e o
  // servidor recusa (409 `cash_close_pending`) o que ela ainda não tinha mostrado.
  const closePendencies = computed(() => pos.value?.cash_runtime?.close_pendencies ?? []);

  // A fila zerou (o envio deu certo): o aviso que mandava enviar não fica na
  // tela cobrando um gesto que já foi feito.
  watch(
    () => offlineSales.unsentCount.value,
    (pending) => {
      const resolution = cashFailure.value?.resolution;
      if (!pending && (resolution === "send_offline_sales" || resolution === "review_offline_sales")) cashFailure.value = null;
    },
  );

  function closeCashShift(payload: {
    amount: string;
    notes: string;
    managerApproval?: ManagerApproval | null;
    /** O cartão e o Pix da venda mista, digitados às cegas (#5257). */
    noncash?: NoncashCount | null;
  }): Promise<boolean> {
    const blocked = cashManagement.value?.blocks_close_when_offline_queue_pending === false
      ? ""
      : cashCloseBlockedByQueue(offlineSales.unsentCount.value, offlineSales.conflictCount.value);
    if (blocked) {
      // A recusa mora no aviso do gesto, não num toast atrás do véu do diálogo
      // (#2952). A fila pendente pede o gesto que a resolve: enviar, ou abrir a
      // lista quando o servidor já recusou alguma venda.
      cashFailure.value = {
        gesture: "close_shift",
        message: blocked,
        resolution: offlineSales.conflictCount.value > 0 ? "review_offline_sales" : "send_offline_sales",
      };
      return Promise.resolve(false);
    }
    const body: Record<string, unknown> = {
      closing_amount: payload.amount || "0",
      notes: payload.notes,
      acknowledged_pending: closePendencies.value.map((item) => item.key),
    };
    if (payload.noncash) body.noncash_count = noncashCountBody(payload.noncash);
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    return run(
      actionHref(actions.value, "close_cash_shift", "/api/v1/backstage/pos/cash/close/"),
      body,
      "O caixa não fechou.",
      "O turno segue aberto e a contagem continua na tela. Tente de novo: repetir não fecha duas vezes.",
      "close_shift",
    );
  }

  // Retirada de gaveta (sangria) exige PIN do gerente. Quem
  // decide é o servidor: a tela envia, e só abre o desafio quando ele recusa com
  // `manager_approval_required`. Assim a regra do que precisa de autorização tem
  // um dono só, e o PDV não precisa adivinhar antes de perguntar.
  function registerCashMovement(payload: {
    kind: string;
    amount: string;
    reason: string;
    managerApproval?: ManagerApproval | null;
  }): Promise<boolean> {
    const body: Record<string, unknown> = {
      kind: payload.kind,
      amount: payload.amount || "0",
      reason: payload.reason,
    };
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    return run(
      actionHref(actions.value, "cash_movement", "/api/v1/backstage/pos/cash/movement/"),
      body,
      "O movimento não entrou no livro-caixa.",
      "A gaveta não abriu e o valor segue na tela. Tente de novo agora: a mesma tentativa não vira dois lançamentos.",
      "movement",
    ).then((ok) => {
      // Só abre depois do servidor aceitar: gaveta aberta por um movimento que
      // foi recusado (PIN errado, caixa fechado) é dinheiro exposto sem lastro.
      if (ok) {
        toast.success(cashMovementDoneMessage(payload.kind, payload.amount));
        void drawer.kick(payload.kind);
        void printMovementReceipt(lastEntryId.value);
      }
      return ok;
    });
  }

  /**
   * Imprime o comprovante e REGISTRA o que aconteceu com o papel.
   *
   * O comprovante nasceu de "sangria sem testemunha" — o mesmo motivo do PIN.
   * Por isso sai sozinho: testemunha que depende de alguém lembrar de clicar
   * não é testemunha.
   *
   * ⚠️ A falha NÃO desfaz o movimento. O dinheiro já saiu e o registro já
   * existe; travar o caixa porque a impressora emperrou seria remédio pior que
   * a doença. O que não pode é a falha passar calada — ela vira registro e
   * toast COM porta de saída: a ação "Tentar de novo" repete a impressão na
   * hora, pelo mesmo caminho e com as mesmas opções.
   */
  async function printMovementReceipt(
    entryId: number | null,
    opts: { reprint?: boolean } = {},
  ): Promise<boolean> {
    if (!entryId) return false;
    const base = `/api/v1/backstage/pos/cash/entry/${entryId}/receipt/`;
    // O terminal na query prende a busca à GAVETA desta superfície — sem ele o
    // servidor cai no primeiro terminal ativo, exato com uma gaveta e errado
    // no dia em que houver balcão + totem.
    const terminalRef = pos.value?.terminal_ref || "";
    const query = new URLSearchParams();
    if (terminalRef) query.set("terminal_ref", terminalRef);
    if (opts.reprint) query.set("reprint", "1");
    const queryString = query.toString();
    const getPath = queryString ? `${base}?${queryString}` : base;
    let outcome: PrintOutcome;
    try {
      const receipt = await action.call<{ payload_b64: string; title: string }>(getPath, { method: "GET" });
      outcome = await drawer.print(receipt.payload_b64, receipt.title);
    } catch (error) {
      // Fragmento em minúscula de propósito: entra DENTRO de "O comprovante não
      // saiu: …", e a saída (ação "Tentar de novo" + onde se resolve) é do toast
      // logo abaixo. Frase inteira aqui duplicaria o sujeito.
      outcome = { status: "failed", detail: httpErrorMessage(error, "o comprovante não ficou pronto") };
    }
    if (outcome.status === "failed") {
      // Nunca só "indisponível": o operador ganha a saída na mão — tentar de
      // novo agora, com as MESMAS opções (uma segunda via que falhou volta
      // como segunda via) — e a instrução curta de por onde o defeito costuma
      // entrar.
      toast.error(`O comprovante não saiu: ${outcome.detail}`, {
        id: paperToastId(paperNoticeId(String(entryId), "cash")),
        // A causa e o gesto vêm no `detail`, na frase do kit (o programa da impressora
        // desligado, a origem recusada, o papel). Aqui só o que vale para todas.
        description: "O movimento está registrado no livro-caixa. Toque em Tentar de novo; se não sair, chame o gerente.",
        action: { label: "Tentar de novo", onClick: () => void printMovementReceipt(entryId, opts) },
      });
    } else if (outcome.status === "skipped") {
      // `skipped` era a falha MUDA desta tela: a sangria entrava no livro, o
      // papel não saía e ninguém ficava sabendo — o operador ia procurar o
      // comprovante na bobina. Não tem "Tentar de novo" porque repetir não
      // resolve configuração ausente; tem o que FALTA e onde se resolve.
      toast.warning(`O comprovante não saiu: ${outcome.detail}`, {
        id: paperToastId(paperNoticeId(String(entryId), "cash")),
        // O `detail` já diz o que fazer a quem está no balcão ("Chame o gerente").
        // "Configure em Terminais do PDV, no Admin" era um segundo destino, de
        // quem configura, na mesma mensagem (beta 05/11, PDV-11/23).
        description: "O movimento está registrado no livro-caixa.",
      });
    } else {
      // O papel fala como a tela do pedido (#5644): impresso só com o papel confirmado;
      // sem confirmação, atenção com o gesto e Imprimir de novo, que sai como segunda
      // via (a primeira pode ter saído). O sucesso calado escondia o papel que não saiu.
      announcePaper(paperSentNotice(Boolean(outcome.confirmed), cashReceiptSays(opts.reprint)), {
        id: paperNoticeId(String(entryId), "cash"),
        reprint: () => void printMovementReceipt(entryId, { reprint: true }),
      });
    }
    // Registrar é o ponto todo: sem isto, papel que faltou parece papel que
    // alguém escondeu. O livro diz o que o papel provou (#5652): `printed` só com o papel confirmado pela
    // impressora; entregue à fila sem confirmação é `sent`, como no papel do pedido.
    const unconfirmed = outcome.status === "printed" && !outcome.confirmed;
    const body = {
      status: unconfirmed ? "sent" : outcome.status,
      detail: outcome.detail,
      terminal_ref: terminalRef,
      reprint: Boolean(opts.reprint),
      job_id: outcome.jobId || "",
      paper_reason: unconfirmed ? outcome.detail : "",
    };
    // Cada resultado é um fato do livro: a chave é deste envio, e a segunda via não apaga o da primeira.
    const key = `${entryId}:${Object.keys(receiptLedger.value).length + 1}`;
    receiptLedger.value = { ...receiptLedger.value, [key]: { state: "idle", base, body, notice: { title: "", description: "" }, resend: false } };
    await sendReceiptResult(key);
    return outcome.status !== "failed";
  }

  // Compartilhado entre as telas do caixa: o aviso segue de pé quando o operador sai e volta.
  const receiptLedger = useState<Record<string, ReceiptLedgerItem>>("pos-cash-receipt-ledger", () => ({}));
  function setReceiptLedger(key: string, patch: Partial<ReceiptLedgerItem>) {
    const current = receiptLedger.value[key];
    if (current) receiptLedger.value = { ...receiptLedger.value, [key]: { ...current, ...patch } };
  }

  /**
   * Leva ao livro o resultado do papel, com tentativas. Se nenhuma passar, o estado fica
   * `failed` e o aviso da tela dá o gesto; o servidor alerta a gerência (`sweep_cash_receipts`).
   * Enquanto envia, o estado é `sending` e o gesto não envia de novo: não há toque duplo.
   */
  async function sendReceiptResult(key: string): Promise<void> {
    const item = receiptLedger.value[key];
    if (!item || item.state === "sending" || item.state === "done") return;
    const resend = item.state === "failed";
    setReceiptLedger(key, { state: "sending", resend });
    let error: unknown;
    for (let attempt = 0; attempt <= RECEIPT_RESULT_RETRY_MS.length; attempt += 1) {
      const wait = RECEIPT_RESULT_RETRY_MS[attempt - 1];
      if (wait) await new Promise((resolve) => setTimeout(resolve, wait));
      try {
        await action.call(item.base, { body: item.body });
        setReceiptLedger(key, { state: "done" });
        // O aviso some porque o estado mudou; a notícia curta só confirma o gesto de quem tocou.
        if (resend) toast.success("Resultado do comprovante registrado no livro-caixa.");
        return;
      } catch (caught) {
        error = caught;
      }
    }
    setReceiptLedger(key, {
      state: "failed",
      notice: {
        title: `O livro-caixa não recebeu o resultado do comprovante: ${httpErrorMessage(error, "o servidor não respondeu")}`,
        description: "O movimento está registrado. Toque em Enviar de novo; se não for, avise a gerência.",
      },
    });
  }

  /** O aviso da tela (`alerts` do `OperatorPageHeader`), derivado do estado do reenvio. */
  const receiptLedgerAlerts = computed<OperatorScreenAlert[]>(() =>
    Object.entries(receiptLedger.value)
      .filter(([, item]) => item.state === "failed" || (item.state === "sending" && item.resend))
      .map(([key, item]) => {
        const sending = item.state === "sending";
        return {
          id: `cash-receipt-ledger:${key}`,
          color: "warning" as const,
          icon: "i-lucide-receipt",
          title: item.notice.title,
          description: item.notice.description,
          action: {
            label: "Enviar de novo",
            loading: sending,
            disabled: sending,
            onSelect: (event: Event) => {
              event.preventDefault();
              void sendReceiptResult(key);
            },
          },
        };
      }),
  );

  /**
   * Segunda via do comprovante de um movimento já lançado, a pedido.
   *
   * Mesmo caminho da primeira impressão (GET → agente → registro do
   * resultado), com `?reprint=1`: o papel sai marcado como segunda via e o
   * resultado entra na trilha. Não passa por `run()` de propósito —
   * reimprimir não muda estado de caixa e não pede refresh.
   */
  function reprintMovementReceipt(entryId: number): Promise<boolean> {
    return printMovementReceipt(entryId, { reprint: true });
  }

  /**
   * Abrir a gaveta sem venda e sem movimento — conferência, troco, o que for.
   *
   * É o único dos quatro momentos que não deixa rastro sozinho: não há pedido
   * nem sangria/suprimento contando a história depois. Por isso passa pelo servidor
   * ANTES de chutar: primeiro a linha na trilha, depois a gaveta. Se o registro
   * falhar, a gaveta não abre — senão sobraria justamente o buraco que a chave
   * física já deixava.
   */
  async function openDrawerWithoutSale(reason: string): Promise<boolean> {
    if (busy.value) return false;
    // No TABLET (o agente não responde nesta máquina) o pedido vai pelo relay:
    // o servidor grava a abertura e o agente do Balcão abre a gaveta. O motivo
    // e a permissão são os mesmos; a autoria é de quem está neste dispositivo.
    // O Balcão com o programa caído não é tablet (o agente já respondeu aqui): o
    // chute local diz na hora por que não abriu, sem esperar o pulso vencer (#5637).
    if (drawerOpening.relay.value?.available && !(await drawer.reachable()) && !drawer.answeredHere()) {
      busy.value = true;
      try {
        const opened = await drawerOpening.open({ purpose: "no_sale", reason });
        // O gesto mora no diálogo "Abrir gaveta": a falha também (#2726).
        if (opened) dismissCashFailure({ gesture: "open_drawer" });
        else cashFailure.value = { gesture: "open_drawer", message: `${drawerOpening.message.value} Tente de novo ou abra com a chave.` };
        return opened;
      } finally {
        busy.value = false;
      }
    }
    const registered = await run(
      actionHref(actions.value, "drawer_open", "/api/v1/backstage/pos/cash/drawer-open/"),
      { purpose: "no_sale", reason, via: "local" },
      "A abertura da gaveta não entrou na trilha.",
      "A gaveta continua fechada: sem registro ela não abre. Tente de novo.",
      "open_drawer",
    );
    if (!registered) return false;
    // O agente recusou depois de a abertura entrar na trilha: o aviso também fica
    // no diálogo, e diz que o registro já existe (repetir registra outra abertura).
    return drawer.kick("no_sale", {
      onFailure: (detail) => {
        cashFailure.value = {
          gesture: "open_drawer",
          message: `A gaveta não abriu: ${detail} A abertura ficou registrada no turno. Tente de novo ou abra com a chave.`,
        };
      },
    });
  }

  // ── Pedido de troco ─────────────────────────────────────────────────────
  //
  // Faltou troco: em vez de o operador atravessar a loja com dinheiro até o
  // cofre — trajeto que a câmera só cobre em parte, e cuja falta só apareceria
  // no fechamento —, ele PEDE, alguém traz, e a troca acontece no balcão entre
  // duas pessoas.
  //
  // ⚠️ NENHUMA destas três funções mexe em dinheiro. Trocar é net zero: saem
  // R$ 50, entram 5×R$ 10, o total da gaveta não muda. Se alguma delas passar
  // por `cash/movement/`, o esperado do fechamento cai por um dinheiro que nunca
  // saiu e o turno fecha com falta fantasma.

  const pendingChangeRequests = computed(
    () => pos.value?.cash_runtime?.pending_change_requests ?? [],
  );

  function requestChange(
    payload: { amount: string; denominations: number[]; note: string },
  ): Promise<boolean> {
    return run(
      actionHref(actions.value, "request_change", "/api/v1/backstage/pos/cash/change-request/"),
      { amount: payload.amount, denominations: payload.denominations, note: payload.note },
      "O pedido de troco não foi enviado.",
      "Ninguém foi avisado ainda. Tente de novo.",
      "request_change",
    );
  }

  /**
   * O gerente atende no balcão: PIN, gaveta abre, a troca acontece à vista.
   *
   * Envia sem aprovação primeiro, como a sangria ao lado: quem decide o que
   * exige assinatura é o SERVIDOR. Duplicar essa regra na tela daria dois donos
   * para a mesma pergunta, e o dia em que divergissem a tela é que estaria
   * errada — mas quem pagaria seria a gaveta.
   */
  function serveChangeRequest(payload: {
    ref: string;
    managerApproval?: ManagerApproval | null;
  }): Promise<boolean> {
    const body: Record<string, unknown> = {};
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    // O valor é lido ANTES: no sucesso o pedido some da lista com o refresh.
    const amountQ = pos.value?.cash_runtime?.pending_change_requests?.find((row) => row.ref === payload.ref)?.amount_q ?? null;
    return run(
      `/api/v1/backstage/pos/cash/change-request/${encodeURIComponent(payload.ref)}/serve/`,
      body,
      // "o pedido", sozinho, é o pedido do CLIENTE em todo o resto do PDV.
      "O pedido de troco não foi atendido.",
      "A gaveta não abriu e o pedido segue na lista. Tente de novo.",
      "serve_change",
    ).then((ok) => {
      // Só depois do `ok`: gaveta aberta por um atendimento recusado (PIN
      // errado, pedido já resolvido) é dinheiro exposto sem lastro.
      if (ok) {
        toast.success(changeServedMessage(amountQ));
        void drawer.kick("change_request");
      }
      return ok;
    });
  }

  // Devolução em dinheiro de venda cancelada. Cancelar não é devolver: o
  // gestor cancela de noite e ninguém abriu gaveta; a pendência fica aqui até
  // quem está com a gaveta aberta entregar as notas, com PIN de gerente (dinheiro
  // sai da gaveta com segunda assinatura, como a sangria). Só então o servidor
  // grava Payman e livro, juntos.
  const pendingCashRefunds = computed(
    () => pos.value?.cash_runtime?.pending_cash_refunds ?? [],
  );

  function refundCash(payload: {
    orderRef: string;
    amountQ: number; // o que a tela mostrou, como no estorno da maquininha
    managerApproval?: ManagerApproval | null;
  }): Promise<boolean> {
    const body: Record<string, unknown> = { amount_q: payload.amountQ };
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    return run(
      `/api/v1/backstage/pos/cash/refund/${encodeURIComponent(payload.orderRef)}/`,
      body,
      "A devolução não foi registrada.",
      "O dinheiro não saiu da gaveta e a devolução segue pendente. Tente de novo: a devolução não sai duas vezes.",
      "refund_cash",
      payload.orderRef,
    ).then((ok) => {
      // A gaveta abre para entregar as notas, e só depois do `ok`: devolução
      // recusada (PIN errado, já devolvida) não pode abrir a gaveta.
      if (ok) void drawer.kick("cash_refund");
      return ok;
    });
  }

  // Estorno na maquininha (venda cancelada ou devolvida, encomenda que ficou
  // mais barata; WP-E6 e P0-2): o sistema
  // não fala com a maquininha, então o operador estorna NELA e registra aqui,
  // com o PIN do gerente (volta dinheiro para o cartão do cliente). Nada sai da
  // gaveta — a gaveta não abre.
  const pendingCardMachineRefunds = computed(
    () => pos.value?.cash_runtime?.pending_card_machine_refunds ?? [],
  );

  // O valor vai junto: é o que a tela mostrou e o operador estornou NA
  // maquininha. Se a encomenda mudou no meio, o servidor recusa sem gravar
  // (409 `card_machine_refund_changed`) em vez de gravar o devido de agora.
  function recordCardMachineRefund(payload: {
    orderRef: string;
    amountQ: number;
    managerApproval?: ManagerApproval | null;
  }): Promise<boolean> {
    const body: Record<string, unknown> = { amount_q: payload.amountQ };
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    return run(
      `/api/v1/backstage/pos/card-machine-refund/${encodeURIComponent(payload.orderRef)}/`,
      body,
      "O estorno não foi registrado.",
      "O estorno segue pendente. Confira na maquininha se ele saiu antes de registrar de novo.",
      "card_machine_refund",
      payload.orderRef,
    );
  }

  // Conta na casa: o cliente acerta (parte d)a conta. Em dinheiro, entra neste
  // turno; pix/cartão é atestado no balcão. O servidor captura por venda inteira
  // (FIFO) e recusa valor que não cobre nem a mais antiga.
  const accountBalances = computed(() => pos.value?.cash_runtime?.account_balances ?? []);

  function settleAccount(payload: {
    customerRef: string;
    amount: string;
    method: string;
    managerApproval?: ManagerApproval | null;
  }): Promise<boolean> {
    const body: Record<string, unknown> = { amount: payload.amount, method: payload.method };
    // Pix/cartão/outro não passam pela gaveta: o servidor pede o gerente
    // (`manager_approval_required`) e a página abre "Quem autoriza?" (beta 07/11).
    if (payload.managerApproval) body.manager_approval = payload.managerApproval;
    return run(
      `/api/v1/backstage/pos/accounts/${encodeURIComponent(payload.customerRef)}/settle/`,
      body,
      "O acerto não foi registrado.",
      "Nada entrou na gaveta e o saldo do cliente não mudou. Tente de novo agora: a mesma tentativa não cobra duas vezes.",
      "settle_account",
    ).then((ok) => {
      // Dinheiro entrando: a gaveta abre para guardar, depois do `ok`.
      if (ok && payload.method === "cash") void drawer.kick("account_settled");
      return ok;
    });
  }

  function cancelChangeRequest(ref: string): Promise<boolean> {
    return run(
      `/api/v1/backstage/pos/cash/change-request/${encodeURIComponent(ref)}/cancel/`,
      {},
      "O pedido de troco não foi cancelado.",
      "Ele segue na lista. Tente de novo.",
      "cancel_change",
    );
  }

  return {
    busy,
    movementKinds,
    shiftRequiredForSale,
    managerChallenge,
    // O erro do gesto com diálogo aberto, para o aviso dentro dele.
    cashFailure,
    cashFailures,
    dismissCashFailure,
    openCashShift,
    recordedFloatQ,
    recordedCorrection,
    correctCashFloat,
    closeCashShift,
    // A fila sem conexão, para as telas do fechamento levarem ao gesto que a
    // resolve quando ela barra o caixa (#2952).
    offlineSales,
    closePendencies,
    offlineReviewSales,
    registerCashMovement,
    // Segunda via do comprovante de movimento — a porta que a promessa
    // "pode ser reimpresso depois" não tinha.
    reprintMovementReceipt,
    // O resultado do papel a caminho do livro: o estado e o aviso derivado dele (#5652).
    receiptLedger,
    receiptLedgerAlerts,
    // Gaveta: a antesala mostra o botão só onde existe caminho de software.
    // Pelo agente do Balcão OU, no tablet, pelo relay do servidor.
    canOpenDrawer: drawerOpening.canOpen,
    drawerOpening,
    drawerUnavailableReason: drawer.unavailableReason,
    // IMPRESSORA, capacidade à parte: o comprovante de sangria/suprimento sai
    // onde há bobina, mesmo que a gaveta deste balcão abra com a chave.
    canPrintReceipt: drawer.canPrint,
    drawerProbing: drawer.probing,
    openDrawerWithoutSale,
    probeDrawer: drawer.probe,
    // Pedido de troco: o dinheiro fica no balcão, o troco vem até ele.
    pendingChangeRequests,
    requestChange,
    serveChangeRequest,
    cancelChangeRequest,
    // Devolução em dinheiro de venda cancelada: o gesto físico, com PIN.
    pendingCashRefunds,
    refundCash,
    // Estorno na maquininha (encomenda que ficou mais barata): registrado com PIN.
    pendingCardMachineRefunds,
    recordCardMachineRefund,
    // Conta na casa: saldos em aberto e o acerto.
    accountBalances,
    settleAccount,
  };
}
