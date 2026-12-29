<script setup lang="ts">
// Últimas vendas — a casa da DANFE depois que a tela da venda passou.
//
// A emissão fiscal é assíncrona: quando a nota autoriza, o operador já está na
// próxima venda. Esta lista responde "autorizou?" e dá os três verbos que o
// balcão precisa a qualquer hora: imprimir a DANFE na bobina (via agente do
// balcão), reenviar por e-mail (o Focus entrega) e reprocessar falha. As ações
// seguem o FATO (a nota existe), nunca o toggle que o operador marcou na venda.
// E um quarto, de exceção: emitir a nota que a regra da casa não emitiu (o
// cliente voltou pedindo), sempre com a autorização de um gerente.
import type { PosFiscalState, POSPaymentDeliveryProjection, POSProjection } from "~/types/pos";
import { toast } from "vue-sonner";

import { ownErrorMessage } from "../../../operator-kit/app/utils/httpError";

import {
  cancelledSaleNotice, cancelSaleRefusalText, danfeSays, fiscalStateLabel, paperOutcomeNotice, receiptSays,
  type CardMachineRefundDue, type PaperSays,
} from "~/presentation/saleResult";
import { announcePaper, dismissPaper, paperNoticeId, reportPaperOutcome } from "~/composables/usePosDanfePrint";

interface RecentSale {
  order_ref: string;
  /** O lugar na lista, comparável como texto; a página seguinte se pede por ele. */
  position?: string;
  status: string;
  created_at_display: string;
  /** A saída da encomenda registrada em outro dia ("Retirada hoje às 14:10"):
   *  é ela que traz o pedido para a lista (a venda fiscal é a da saída). */
  handoff_display?: string;
  total_display: string;
  payment_label: string;
  customer_name: string;
  fiscal_status: string;
  fiscal_label: string;
  /** O estado canônico da nota (o mesmo da tela de resultado). Opcional: o
   *  backend pode chegar depois; sem ele valem `fiscal_status`/`fiscal_label`. */
  fiscal_state?: PosFiscalState;
  fiscal_links: Array<{ label: string; url: string }>;
  nfce_number: string;
  email_sent: boolean;
  receipt_email: string;
  can_print_danfe: boolean;
  can_resend_email: boolean;
  can_requeue_fiscal: boolean;
  /** O que o servidor confere no reprocessar: a nota que esta lista leu e quem a leu. */
  fiscal_requeue?: { base_revision: string; expected_actor_id: number | null } | null;
  /** A regra da casa não emitiu e a emissão avulsa pode sair (o servidor decide
   *  e impõe de novo). Opcional: backend anterior não manda. */
  can_emit_fiscal?: boolean;
  /** Ainda dentro da janela do desfazer (o servidor decide e impõe). */
  can_cancel: boolean;
  payment_delivery?: POSPaymentDeliveryProjection;
}

const props = defineProps<{
  open: boolean;
  pos: POSProjection | null;
  /** Quem CONTINUA operando depois da assinatura do gerente. Ver OperatorManagerAuth. */
  operatorName?: string;
}>();
// `cancelled` sobe para a tela de venda limpar o vestígio da mesma venda
// (tela de resultado, chip de PIX pendente) e recarregar a Projection.
const emit = defineEmits<{ "update:open": [boolean]; cancelled: [string] }>();

const apiPath = useApiPath();
const agent = useCounterAgent(computed(() => props.pos));
// A bobina só existe onde existe agente; sem ele os botões de impressão
// esconderiam uma promessa que esta lista não tem como cumprir.
const canPrintOnAgent = computed(() => agent.canPrint.value);
const djangoOrigin = computed(() => String(useRuntimeConfig().public.djangoBaseUrl || ""));

const sales = ref<RecentSale[]>([]);
const loading = ref(false);
const busyRef = ref("");
const emailPromptRef = ref("");
const emailDraft = ref("");

const hasMore = ref(false);

/** Traz a página que vem depois de `before` (vazio: o topo) e a troca no lugar dela. Devolve
 *  onde começa a página seguinte já carregada, ou vazio quando não há. */
async function load(before = ""): Promise<string> {
  loading.value = true;
  try {
    const response = await $fetch<{ sales: RecentSale[]; has_more?: boolean }>(
      apiPath("/api/v1/backstage/pos/recent-sales/"),
      { credentials: "include", ...(before ? { query: { before } } : {}) },
    );
    const at = (sale: RecentSale) => sale.position || "";
    // O ponto de partida saiu da lista enquanto a página vinha: ela não encosta em nada.
    if (before && !sales.value.some((sale) => at(sale) === before)) return "";
    const page = response.sales || [];
    const end = page.length ? at(page.at(-1)!) : "";
    const fresh = new Set(page.map((sale) => sale.order_ref));
    const below = sales.value.filter((sale) => !before || at(sale) < before);
    // As mais antigas só ficam se a página alcança as que já estavam: senão faltaria venda no meio.
    const joins = Boolean(response.has_more) && below.some((sale) => at(sale) >= end);
    const older = joins ? below.filter((sale) => at(sale) < end && !fresh.has(sale.order_ref)) : [];
    const newer = before ? sales.value.filter((sale) => at(sale) >= before && !fresh.has(sale.order_ref)) : [];
    if (!older.length) hasMore.value = Boolean(response.has_more);
    sales.value = [...newer, ...page, ...older];
    return older.length ? end : "";
  } catch {
    // A lista se repõe sozinha: enquanto o painel está aberto, um poll de 5s
    // refaz esta chamada. A saída diz isso em vez de pedir um gesto que o
    // operador não precisa dar.
    toast.error("A lista das últimas vendas não carregou. Ela tenta sozinha a cada poucos segundos; feche e reabra o painel para forçar.");
    return "";
  } finally {
    loading.value = false;
  }
}

/** Tudo o que já foi carregado, página a página: ao abrir, no "Atualizar" e depois de um gesto. */
async function refresh() {
  let next = "";
  do next = await load(next); while (next);
}

watch(() => props.open, (open) => {
  if (open) void refresh();
});

// Chegar ao fim do que está carregado traz a página seguinte.
const listEnd = ref<HTMLElement | null>(null);
const atEnd = ref(false);
useIntersectionObserver(listEnd, ([entry]) => {
  atEnd.value = Boolean(entry?.isIntersecting);
  if (atEnd.value) void load(sales.value.at(-1)?.position);
});

// Cada volta confere o topo e mais uma página: a que falta trazer, com o fim à vista, ou a
// próxima das já carregadas, para a nota autorizar na tela também lá embaixo.
let turn = "";
async function poll() {
  const second = await load();
  if (hasMore.value && atEnd.value) await load(sales.value.at(-1)?.position);
  else if (second) turn = await load(turn || second);
}

// A nota "pendente" vira "autorizada" segundos depois da venda; enquanto o
// painel está aberto, um poll calmo mantém a lista honesta sem F5.
let pollTimer: ReturnType<typeof setInterval> | null = null;
watch(() => props.open, (open) => {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  if (open) pollTimer = setInterval(() => void poll(), 5000);
});
onBeforeUnmount(() => { if (pollTimer) clearInterval(pollTimer); });

// O papel reimpresso fala como a tela do pedido (#5644). Com o painel aberto, mora na
// linha da venda: o aviso do topo fica atrás do véu e não recebe toque. Fechado, é o aviso.
type SalePaper = "danfe" | "receipt";
type PaperEnd = { status: string; detail: string; confirmed?: boolean };
const SAYS: Record<SalePaper, (orderRef?: string) => PaperSays> = { danfe: danfeSays, receipt: receiptSays };
const papers = reactive(new Map<string, Partial<Record<SalePaper, PaperEnd>>>());

function saleLines(orderRef: string) {
  return (["receipt", "danfe"] as const).flatMap((kind) => {
    const end = papers.get(orderRef)?.[kind];
    return end ? [{ kind, line: paperOutcomeNotice(end, SAYS[kind]()) }] : [];
  });
}

function reprintPaper(sale: RecentSale, paper: SalePaper) {
  return paper === "danfe" ? printDanfe(sale) : printReceipt(sale);
}

// A chave é a da via em todo o PDV: o aviso desta tela troca o do fechamento da venda.
function toastPaper(sale: RecentSale, paper: SalePaper, end: PaperEnd) {
  announcePaper(paperOutcomeNotice(end, SAYS[paper](sale.order_ref)), {
    id: paperNoticeId(sale.order_ref, paper),
    reprint: () => void reprintPaper(sale, paper),
    alsoOnFailure: paper === "danfe" ? danfeOnScreen(sale.order_ref) : undefined,
  });
}

// A linha assume: sai o aviso vivo da via (o do fechamento da venda, ou o desta tela).
const lineTakesOver = (orderRef: string, paper: SalePaper) => dismissPaper(paperNoticeId(orderRef, paper));

function settlePaper(sale: RecentSale, paper: SalePaper, end: PaperEnd) {
  papers.set(sale.order_ref, { ...papers.get(sale.order_ref), [paper]: end });
  if (props.open) lineTakesOver(sale.order_ref, paper);
  else toastPaper(sale, paper, end);
}

// Ao fechar, a falha que ninguém resolveu vira o aviso sem prazo, e o resto sai da linha;
// ao reabrir, ela volta à linha e o aviso (atrás do véu, sem toque) sai.
const unresolved = (end?: PaperEnd) => (end && end.status !== "printed" ? end : undefined);
watch(() => props.open, (open) => {
  for (const sale of sales.value) {
    for (const paper of ["danfe", "receipt"] as const) {
      const end = unresolved(papers.get(sale.order_ref)?.[paper]);
      if (end && open) lineTakesOver(sale.order_ref, paper);
      else if (end) toastPaper(sale, paper, end);
    }
  }
  if (!open) for (const [ref, ends] of papers) papers.set(ref, { danfe: unresolved(ends.danfe), receipt: unresolved(ends.receipt) });
});

// O carimbo "2ª via" é do servidor (`danfe_printed_at` em Order.data): esta
// tela não chuta mais por heurística de venda completa + e-mail enviado.
async function printDanfe(sale: RecentSale) {
  busyRef.value = sale.order_ref;
  try {
    const response = await $fetch<{ payload_b64: string; title: string }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(sale.order_ref)}/danfe-escpos/`),
      { method: "POST", credentials: "include" },
    );
    const outcome = await agent.print(response.payload_b64, response.title);
    // O relato fecha o alerta do papel que não saiu no fechamento (ou abre um novo).
    void reportPaperOutcome(apiPath, sale.order_ref, "danfe", outcome);
    settlePaper(sale, "danfe", outcome);
  } catch (error) {
    settlePaper(sale, "danfe", { status: "failed", detail: messageOf(error) });
  } finally {
    busyRef.value = "";
  }
}

// A segunda saída da falha, para quem tem acesso: a nota aberta na tela.
function danfeOnScreen(orderRef: string) {
  if (!props.pos?.danfe_screen_allowed || !djangoOrigin.value) return undefined;
  return {
    label: "Ver a nota na tela",
    onClick: () => window.open(`${djangoOrigin.value}/fiscal/danfe/${encodeURIComponent(orderRef)}/`, "_blank", "noopener"),
  };
}

// Recibo não fiscal reimpresso da bobina — o servidor compõe do que a venda
// gravou e decide sozinho o carimbo de 2ª via (`receipt_printed_at`).
async function printReceipt(sale: RecentSale) {
  busyRef.value = sale.order_ref;
  try {
    const response = await $fetch<{ payload_b64: string; title: string }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(sale.order_ref)}/receipt-escpos/`),
      { method: "POST", credentials: "include" },
    );
    const outcome = await agent.print(response.payload_b64, response.title);
    void reportPaperOutcome(apiPath, sale.order_ref, "receipt", outcome);
    settlePaper(sale, "receipt", outcome);
  } catch (error) {
    settlePaper(sale, "receipt", { status: "failed", detail: messageOf(error) });
  } finally {
    busyRef.value = "";
  }
}

function openEmailPrompt(sale: RecentSale) {
  emailPromptRef.value = sale.order_ref;
  emailDraft.value = sale.receipt_email;
}

async function resendEmail(sale: RecentSale) {
  busyRef.value = sale.order_ref;
  try {
    const response = await $fetch<{ detail: string }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(sale.order_ref)}/resend-fiscal-email/`),
      { method: "POST", credentials: "include", body: { email: emailDraft.value.trim() } },
    );
    toast.success(response.detail || "E-mail a caminho.");
    emailPromptRef.value = "";
  } catch (error) {
    toast.error(messageOf(error));
  } finally {
    busyRef.value = "";
  }
}

async function sendPaymentNotice(sale: RecentSale) {
  const requested = sale.payment_delivery?.action;
  if (!requested) return;
  busyRef.value = sale.order_ref;
  try {
    const response = await $fetch<{ payment_delivery?: POSPaymentDeliveryProjection }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(sale.order_ref)}/send-payment-notice/`),
      { method: "POST", credentials: "include", body: { action: requested } },
    );
    if (response.payment_delivery) sale.payment_delivery = response.payment_delivery;
    toast.success(response.payment_delivery?.notice || "Cobrança colocada na fila de envio.");
  } catch (error) {
    const delivery = (error as { data?: { payment_delivery?: POSPaymentDeliveryProjection } } | null)?.data?.payment_delivery;
    if (delivery) sale.payment_delivery = delivery;
    toast.error(messageOf(error));
  } finally {
    busyRef.value = "";
  }
}

// Uma chave por intenção (venda e nota lida): o toque repetido depois da resposta
// perdida devolve o mesmo resultado em vez de pedir outra emissão. Com resposta do
// servidor, a intenção acabou e o próximo toque é outra.
let requeueAttempt: { orderRef: string; revision: string; id: string } | null = null;

async function requeueFiscal(sale: RecentSale) {
  if (busyRef.value === sale.order_ref) return;
  busyRef.value = sale.order_ref;
  const revision = sale.fiscal_requeue?.base_revision ?? "";
  if (requeueAttempt?.orderRef !== sale.order_ref || requeueAttempt.revision !== revision) {
    requeueAttempt = { orderRef: sale.order_ref, revision, id: newClientRequestId() };
  }
  try {
    await $fetch(
      apiPath(`/api/v1/backstage/orders/${encodeURIComponent(sale.order_ref)}/requeue-fiscal/`),
      { method: "POST", credentials: "include", body: { ...sale.fiscal_requeue, idempotency_key: requeueAttempt.id } },
    );
    requeueAttempt = null;
    toast.success(`NFC-e de ${sale.order_ref} enviada de novo. A lista mostra quando ela for autorizada.`);
  } catch (error) {
    if (httpError(error).status) {
      requeueAttempt = null;
      toast.error(`${messageOf(error)} A NFC-e não foi enviada de novo. Confira a nota na lista antes de repetir.`);
    } else {
      toast.error(`A resposta não chegou. Confira na lista se a NFC-e de ${sale.order_ref} foi enviada antes de repetir.`);
    }
  } finally {
    busyRef.value = "";
  }
  await refresh();
}

// Emissão avulsa: a venda não pediu nota, o cliente voltou pedindo. Exceção
// auditada — o MESMO diálogo de gerente das outras exceções do PDV
// (`OperatorManagerAuth`, crachá ou PIN), e quem assina fica gravado no pedido.
// O erro fica INLINE no diálogo (PIN errado se corrige ali); recusa de negócio
// (venda antiga, nota já em andamento) fecha o diálogo e vira toast.
const emitTargetRef = ref("");
const emitDialogOpen = ref(false);
const emitBusy = ref(false);
const emitError = ref("");

function openEmitFiscal(sale: RecentSale) {
  emitTargetRef.value = sale.order_ref;
  emitError.value = "";
  emitDialogOpen.value = true;
}

async function submitEmitFiscal(aprovacao: Record<string, string>) {
  const orderRef = emitTargetRef.value;
  if (!orderRef || emitBusy.value) return;
  emitBusy.value = true;
  emitError.value = "";
  try {
    const response = await $fetch<{ detail?: string }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/emit-fiscal/`),
      { method: "POST", credentials: "include", body: { manager_approval: aprovacao } },
    );
    emitDialogOpen.value = false;
    emitTargetRef.value = "";
    toast.success(response?.detail || `NFC-e de ${orderRef} em emissão.`);
    await refresh();
  } catch (error) {
    const failure = httpError(error);
    const data = failure.data as { detail?: string; error?: { field?: string; message?: string; recovery?: string } } | null;
    if (data?.error?.field === "manager_approval") {
      emitError.value = data.error.recovery || data.error.message || messageOf(error);
    } else {
      emitDialogOpen.value = false;
      // Nota fiscal não ganha "tente de novo": a emissão é assíncrona e a lista é
      // quem diz se ela saiu. Conferir primeiro é o gesto certo aqui.
      toast.error(`${data?.detail || messageOf(error)} A nota não foi emitida. Confira a venda na lista antes de pedir de novo.`);
    }
  } finally {
    emitBusy.value = false;
  }
}

function messageOf(error: unknown): string {
  const data = (error as { data?: { detail?: string } } | null)?.data;
  // Último recurso de CAUSA, quando o servidor não mandou `detail` e o erro não é nosso:
  // aqui realmente não se sabe o que houve, e inventar um motivo seria pior. O ruído do
  // ofetch ("Failed to fetch") não passa por `ownErrorMessage`. A saída é de quem chama —
  // as três chamadas abaixo a trazem.
  return data?.detail || ownErrorMessage(error) || "Não deu para concluir a ação.";
}

// Cancelar venda DESTA lista: a correção sobrevive à saída da tela de
// resultado. O mesmo diálogo (PIN/crachá de gerente) e a mesma janela da tela
// de venda — o servidor valida a janela de novo, sempre.
const saleCorrection = computed(() => props.pos?.checkout?.capabilities?.sale_correction ?? null);
const cancelDialogOpen = ref(false);
const cancelTargetRef = ref("");
// O valor que o gerente assina, lido da linha que a Caixa tocou (P1-6).
const cancelTargetTotal = ref("");
const cancelReason = ref("");
const cancelBusy = ref(false);
const cancelError = ref("");

function openCancel(sale: RecentSale) {
  cancelTargetRef.value = sale.order_ref;
  cancelTargetTotal.value = `R$ ${sale.total_display}`;
  cancelReason.value = "";
  cancelError.value = "";
  cancelDialogOpen.value = true;
}

// O cancelamento é mutação de dinheiro e o servidor exige `client_request_id`
// (sem ele, 422 "Identifique a tentativa…", beta 07/11). A MESMA tentativa
// (pedido + motivo) reusa a chave: o PIN errado que se corrige e o clique duplo
// não viram dois cancelamentos; mudar o pedido ou o motivo é tentativa nova.
// Mesmo contrato do cancelamento da tela de resultado (`usePosSale`).
let cancelAttempt: { orderRef: string; reason: string; id: string } | null = null;

function newClientRequestId(): string {
  const random = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `pos:${random}`;
}

async function submitCancel(aprovacao: Record<string, string>) {
  const orderRef = cancelTargetRef.value;
  if (!orderRef || cancelBusy.value) return;
  cancelBusy.value = true;
  cancelError.value = "";
  try {
    const reason = cancelReason.value.trim();
    if (!cancelAttempt || cancelAttempt.orderRef !== orderRef || cancelAttempt.reason !== reason) {
      cancelAttempt = { orderRef, reason, id: newClientRequestId() };
    }
    const response = await $fetch<{ card_machine_refund?: CardMachineRefundDue | null }>(apiPath("/api/v1/backstage/pos/sale/recent/cancel/"), {
      method: "POST",
      credentials: "include",
      body: {
        order_ref: orderRef,
        manager_approval: aprovacao,
        client_request_id: cancelAttempt.id,
        ...(reason ? { reason } : {}),
      },
    });
    cancelAttempt = null;
    cancelDialogOpen.value = false;
    cancelTargetRef.value = "";
    cancelReason.value = "";
    const notice = cancelledSaleNotice(response?.card_machine_refund, `O pedido ${orderRef} foi cancelado dentro da janela do operador.`);
    toast[notice.tone](notice.title, { description: notice.description, duration: notice.duration });
    emit("cancelled", orderRef);
    await refresh();
  } catch (error) {
    // O erro fica INLINE no diálogo aberto: toast com o diálogo fechando leria
    // como sucesso — mesma lição do cancelamento na tela de venda.
    const failure = (httpError(error).data as { error?: { code?: string; message?: string; recovery?: string } } | null)?.error;
    cancelError.value = cancelSaleRefusalText(failure) || messageOf(error);
  } finally {
    cancelBusy.value = false;
  }
}

// O chip fala o MESMO rótulo da tela de resultado quando o servidor manda o
// estado canônico; sem ele, o rótulo pronto do servidor. A venda cancelada sem
// nota (`not_issued`) também usa o rótulo do servidor: só ele sabe se o Pix
// chegou a confirmar ("... antes do pagamento"), a mesma frase do Gestor.
// As outras vendas canceladas dizem que foram canceladas, com nota ou sem.
const saysCancelled = (sale: RecentSale) => sale.status === "cancelled" && sale.fiscal_state !== "not_issued";
function fiscalChipLabel(sale: RecentSale): string {
  if (saysCancelled(sale)) return "Venda cancelada";
  if (!sale.fiscal_state || sale.fiscal_state === "not_issued") return sale.fiscal_label;
  return fiscalStateLabel(sale.fiscal_state);
}
function fiscalChipStatus(sale: RecentSale): string {
  if (saysCancelled(sale)) return "cancelled";
  if (!sale.fiscal_state) return sale.fiscal_status;
  return sale.fiscal_state === "not_expected" ? "not_requested" : sale.fiscal_state;
}
// Cor só funcional (design neutro de operador): o chip fiscal informa estado.
function fiscalChipClass(status: string): string {
  if (status === "authorized") return "bg-success/10 text-success border-success/30";
  if (status === "failed") return "bg-destructive/10 text-destructive border-destructive/30";
  if (status === "cancelled") return "bg-muted text-muted-foreground border-border";
  if (status === "not_requested") return "bg-muted text-muted-foreground border-border";
  if (status === "not_issued") return "bg-muted text-muted-foreground border-border";
  // Encomenda: a nota está marcada para a saída — não há nada a fazer agora.
  if (status === "awaiting_pickup" || status === "awaiting_delivery") return "bg-muted text-muted-foreground border-border";
  return "bg-warning/10 text-warning border-warning/30";
}
</script>

<template>
  <!-- A gaveta é o `NuxtSlideover`, da mesma família do `OperatorManagerAuth`:
       com a gaveta antiga (`UiSheet`, overlay em z-50) as duas autorizações de
       gerente abertas daqui (cancelar, emitir a nota) nasciam POR BAIXO dela,
       escuras e sem clique (achado no alpha, 29/10/2026). -->
  <NuxtSlideover
    :open="open"
    title="Últimas vendas"
    description="Vendas do balcão nas últimas 24 horas, e encomendas retiradas ou entregues."
    :ui="{ content: 'sm:max-w-lg' }"
    data-recent-sales-sheet
    @update:open="(v) => emit('update:open', v)"
  >
    <template #actions>
      <NuxtButton type="button" color="neutral" variant="outline" size="md" aria-label="Atualizar as últimas vendas" :disabled="loading" @click="refresh">
        <Icon name="lucide:refresh-cw" class="size-4" :class="loading ? 'animate-spin' : ''" />
      </NuxtButton>
    </template>

    <template #body>
      <div>
        <p v-if="!loading && !sales.length" class="py-8 text-center text-sm text-muted-foreground">
          Nenhuma venda nas últimas 24 horas, nem encomenda retirada ou entregue.
        </p>
        <ul class="grid gap-3">
          <li v-for="sale in sales" :key="sale.order_ref" class="rounded-md border border-border p-3">
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <p class="flex items-center gap-2 text-sm font-medium text-foreground">
                  <span class="tabular-nums text-muted-foreground">{{ sale.created_at_display }}</span>
                  <span class="truncate font-mono text-xs">{{ sale.order_ref }}</span>
                </p>
                <p class="mt-0.5 text-xs text-muted-foreground">
                  R$ {{ sale.total_display }} · {{ sale.payment_label }}
                  <template v-if="sale.customer_name"> · {{ sale.customer_name }}</template>
                </p>
                <p v-if="sale.handoff_display" class="mt-0.5 text-xs font-medium text-foreground" data-sale-handoff>
                  {{ sale.handoff_display }}
                </p>
              </div>
              <span
                class="shrink-0 rounded-full border px-2 py-0.5 text-xs font-medium"
                :class="fiscalChipClass(fiscalChipStatus(sale))"
                data-fiscal-chip
              >
                {{ fiscalChipLabel(sale) }}
              </span>
            </div>

            <p
              v-if="sale.payment_delivery?.notice"
              class="mt-2 flex items-start gap-1 text-xs text-muted-foreground"
              data-payment-delivery
            >
              <Icon name="lucide:message-circle-more" class="mt-0.5 size-3.5 shrink-0" />
              {{ sale.payment_delivery.notice }}
            </p>

            <div v-if="canPrintOnAgent || sale.can_print_danfe || sale.can_requeue_fiscal || sale.can_emit_fiscal || sale.can_cancel || sale.payment_delivery?.action" class="mt-2 flex flex-wrap items-center gap-2">
              <!-- Recibo não fiscal: qualquer venda reimprime, a qualquer hora.
                   Só aparece onde há agente; a bobina é o único transporte da
                   reimpressão (o diálogo do navegador só existe na venda viva). -->
              <NuxtButton
                v-if="canPrintOnAgent"
                type="button" color="neutral" variant="outline" size="md" class="gap-1"
                :disabled="busyRef === sale.order_ref"
                @click="printReceipt(sale)"
              >
                <Icon name="lucide:printer" class="size-3.5" />
                Recibo
              </NuxtButton>
              <NuxtButton
                v-if="sale.can_print_danfe"
                type="button" color="neutral" variant="outline" size="md" class="gap-1"
                :disabled="busyRef === sale.order_ref"
                @click="printDanfe(sale)"
              >
                <Icon name="lucide:receipt-text" class="size-3.5" />
                DANFE
              </NuxtButton>
              <NuxtButton
                v-if="sale.payment_delivery?.action"
                type="button" color="neutral" variant="outline" size="md" class="gap-1"
                :disabled="busyRef === sale.order_ref"
                data-action="send-payment-notice"
                @click="sendPaymentNotice(sale)"
              >
                <Icon name="lucide:send" class="size-3.5" />
                {{ sale.payment_delivery.action_label }}
              </NuxtButton>
              <NuxtButton
                v-if="sale.can_resend_email"
                type="button" color="neutral" variant="outline" size="md" class="gap-1"
                :disabled="busyRef === sale.order_ref"
                @click="openEmailPrompt(sale)"
              >
                <Icon name="lucide:mail" class="size-3.5" />
                <!-- ⚠️ Este botão só ABRE o campo de e-mail. Quem envia é o
                     "Enviar" que aparece ali dentro — dizia "Enviar e-mail" e
                     não enviava nada. -->
                {{ sale.email_sent ? "E-mail da nota (já enviada)" : "E-mail da nota" }}
              </NuxtButton>
              <NuxtButton
                v-if="sale.can_requeue_fiscal"
                type="button" color="neutral" variant="outline" size="md"
                class="gap-1 border-destructive/40 text-destructive hover:bg-destructive/10"
                :disabled="busyRef === sale.order_ref"
                @click="requeueFiscal(sale)"
              >
                <Icon name="lucide:rotate-ccw" class="size-3.5" />
                <!-- Sem reticências: o toque reenvia na hora, não abre nada. É o
                     MESMO nome do gesto no Gestor de pedidos (`requeue-fiscal`):
                     um gesto, um nome, em toda superfície de operador. -->
                Reprocessar NFC-e
              </NuxtButton>
              <!-- Emissão avulsa: a regra da casa não emitiu. Botão NEUTRO — não
                   há nada errado com a venda; o gerente é pedido no toque. -->
              <NuxtButton
                v-if="sale.can_emit_fiscal"
                type="button" color="neutral" variant="outline" size="md" class="gap-1"
                :disabled="busyRef === sale.order_ref || emitBusy"
                data-action="emit-fiscal"
                @click="openEmitFiscal(sale)"
              >
                <Icon name="lucide:file-plus" class="size-3.5" />
                <!-- Par do chip "NFC-e não solicitada" (dono, 07/11/2026): o verbo
                     claro do que o toque faz. Reticências: o toque abre a
                     autorização do gerente. Não é "Tentar novamente" (nunca houve
                     tentativa) nem "Solicitar autorização" (a mesma tela já pede a
                     autorização do GERENTE). -->
                Solicitar NFC-e…
              </NuxtButton>
              <!-- Desfazer dentro da janela: exceção auditada, sempre com o
                   desafio gerencial do mesmo diálogo da tela de venda. -->
              <NuxtButton
                v-if="sale.can_cancel"
                type="button" color="neutral" variant="outline" size="md"
                class="gap-1 border-destructive/40 text-destructive hover:bg-destructive/10"
                :disabled="busyRef === sale.order_ref || cancelBusy"
                @click="openCancel(sale)"
              >
                <Icon name="lucide:undo-2" class="size-3.5" />
                Cancelar venda
              </NuxtButton>
            </div>

            <!-- O papel reimpresso desta venda: a linha mora aqui, onde está o toque. -->
            <PosPaperLine
              v-for="paper in saleLines(sale.order_ref)"
              :key="paper.kind"
              class="mt-2"
              :line="paper.line"
              :busy="busyRef === sale.order_ref"
              :also="paper.kind === 'danfe' ? danfeOnScreen(sale.order_ref) : null"
              v-bind="{ [`data-${paper.kind}-paper`]: paper.line.tone }"
              @reprint="reprintPaper(sale, paper.kind)"
            />

            <!-- Consulta pública da nota (Focus/SEFAZ): os links já viajavam na
                 projection; agora a tela os entrega em vez de engoli-los. -->
            <p v-if="sale.fiscal_links.length" class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <span>Consulta da nota:</span>
              <a
                v-for="link in sale.fiscal_links"
                :key="link.url"
                :href="link.url"
                target="_blank" rel="noopener"
                class="underline underline-offset-2 hover:text-foreground"
              >
                {{ link.label }}
              </a>
            </p>

            <div v-if="emailPromptRef === sale.order_ref" class="mt-2 flex items-center gap-2">
              <UiInput
                v-model="emailDraft"
                type="email"
                placeholder="cliente@email.com"
                class="h-8 text-sm"
                @keydown.enter.prevent="resendEmail(sale)"
              />
              <NuxtButton
                type="button" size="md"
                :disabled="!emailDraft.trim() || busyRef === sale.order_ref"
                @click="resendEmail(sale)"
              >
                Enviar
              </NuxtButton>
            </div>
          </li>
          <li v-if="hasMore" :key="`fim-${sales.at(-1)?.position}`" ref="listEnd" aria-hidden="true" class="h-px" data-recent-sales-end />
        </ul>
        <MoreBelow contained />
      </div>
    </template>
  </NuxtSlideover>

  <!-- Confirmação destrutiva + desafio gerencial — o MESMO diálogo da tela de
       venda; a janela anunciada é a do contrato e o servidor a valida de novo. -->
  <PosCancelSaleDialog
    v-model:open="cancelDialogOpen"
    v-model:reason="cancelReason"
    :order-ref="cancelTargetRef"
    :total-display="cancelTargetTotal"
    :operator-name="props.operatorName || ''"
    :max-age-minutes="saleCorrection?.max_age_minutes || 0"
    :busy="cancelBusy"
    :error="cancelError"
    :managers="pos?.managers"
    @confirm="(username, pin) => submitCancel({ username, pin })"
    @confirm-badge="(badge) => submitCancel({ badge })"
  />

  <!-- Emissão avulsa da NFC-e: o mesmo diálogo de gerente das outras exceções. -->
  <OperatorManagerAuth
    v-model:open="emitDialogOpen"
    action="emit_fiscal"
    :managers="pos?.managers || []"
    :busy="emitBusy"
    :error="emitError"
    @authorize="(username, pin) => submitEmitFiscal({ username, pin })"
    @authorize-badge="(badge) => submitEmitFiscal({ badge })"
  />
</template>
