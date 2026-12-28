<script setup lang="ts">
// ENCOMENDAS · DETALHE — o MESMO detalhe do pedido do Gestor, no balcão.
//
// Decisão do dono (28/09/2026): o detalhe do Gestor e o da encomenda são telas
// IRMÃS. As seções (resumo, cliente, nota fiscal, itens, observação do cliente,
// nota da cozinha, histórico com comentários) são do `OperatorOrderDetail` do
// kit; a leitura é a do Gestor no contexto "pos" (`order.counter` traz o que é
// do balcão). Aqui fica só o que é do balcão, no PAINEL DO BALCÃO (S5 do
// redesenho, P3 do dono em 02/10): à direita e fixo em tela larga, antes do
// detalhe em tela estreita. O PDV não usa os slots `#summary` e `#actions` do
// kit; o Gestor continua usando.
//
// - quem, a situação e o SALDO (quanto falta receber);
// - os gestos (ENCOMENDAS-PDV-PLAN, WP-E3/E4/E6), em três alturas: o principal,
//   **Receber e entregar** (ou só **Entregar**, quando já está paga), na largura
//   inteira. Receber abre a MESMA tela de Pagamento da venda, com o saldo como
//   total (`PosPreorderBalancePayment`, EXCELENCIA-PDV WP-E5): gesto de dinheiro
//   tem uma tela só (dono, 16/11/2026); os de uso médio (**Editar**, **Reagendar**, **Imprimir Via Pedido**)
//   lado a lado; **Cancelar** separado, no pé. Cada um só quando o servidor diz
//   que pode (`hand_over`, `edit`, `reschedule`, `cancel`). Quando não pode
//   entregar, a tela diz por quê em vez de mostrar botão apagado. **Editar** abre
//   a própria tela de venda em modo edição (`/?edit=<ref>`); com a NFC-e já
//   autorizada o servidor fecha a edição e o gesto vira **Cancelar e refazer**;
// - o ENTREGADOR (TaOn) na encomenda de entrega da casa (`PosCourierPanel`): o
//   estado da corrida e o Chamar, com o bloco e as ações do Gestor (dono, 13/10);
// - o atalho **Comentar no histórico**, que leva ao campo do kit;
// - uma etiqueta de estado só, a do balcão (P5 do dono, 02/10): o resumo do kit
//   vem sem a etiqueta de status do pedido (`show-status`), que o Gestor mantém;
// - os diálogos de cada gesto;
// - a TROCA do item que falta (#2765): o "Trocar por <produto>" do diálogo
//   "Resolver" do Gestor abre aqui com `?swap=<sku>`. O endereço leva só a
//   intenção; as alternativas vêm do servidor, na hora (`usePosPreorderSwap`), e
//   o foco vai para o item a trocar. Sem `swap`, ou com SKU fora do pedido, a
//   página abre como sempre.
import { toast } from "vue-sonner";

import type { ManagerApproval } from "~/composables/usePosCashSession";
import type { BalancePixStatus, HandOverBody } from "~/presentation/balanceCharge";
import type { POSPaymentResultProjection } from "~/types/pos";
import { requiresOpenShiftForSale } from "~/presentation/cash";
import { orderUrl } from "~/presentation/crossAppLinks";
import { PREORDERS_HOME, preorderBackTarget, promiseAlert } from "~/presentation/preorderDetail";
import { handOverCta, redoNotice } from "~/presentation/preorderActions";
import { customerLine, moneyLine, rowShowsSituation, situationTone } from "~/presentation/preorders";
import { courierPanelVisible, showsDeliveryExitNotice } from "~/presentation/courier";
import {
  SWAP_LOAD_FAILED,
  SWAP_RETRY,
  queryWithoutSwap,
  swapFocus,
  swapSkusFromQuery,
  swapUnsearchedTitle,
} from "~/presentation/preorderSwap";
import type { PreorderSwapItem, PreorderSwapOption } from "~/types/preorders";
import type { OperatorScreenAlert } from "../../../../operator-kit/app/presentation/screenState";
import { canComment, detailAction, toneBadge } from "../../../../operator-kit/app/presentation/orderDetail";
import type { OperatorActionBarAction } from "../../../../operator-kit/app/presentation/actionBar";
import type { OperatorHeaderAction } from "../../../../operator-kit/app/presentation/pageHeader";

const route = useRoute();
const router = useRouter();
const ref_ = computed(() => String(route.params.ref || ""));

useHead({ title: () => `Encomenda ${ref_.value}` });

const { pos, pending: posPending, refresh: refreshPos } = await usePosTerminal();

const { detail, pending, error, refresh } = usePosPreorderDetail(ref_);
const counter = computed(() => detail.value?.counter ?? null);
const card = computed(() => counter.value?.card ?? null);
const runtimeConfig = useRuntimeConfig();
const ordersUrl = computed(() => orderUrl(String(runtimeConfig.public.ordersUrl || ""), ref_.value));
const notFound = computed(() => !!error.value && httpError(error.value).status === 404);

const tickets = usePosOrderTickets(pos);

async function printTicket() {
  if (await tickets.printOne(ref_.value)) await refresh();
}

// ── Os gestos ──
const { operator: activeOperator } = useOperatorLock("cashman.operate_pos");
const actions = usePosPreorderActions({ detail, pos, refresh });
// Recebendo o saldo: a tela de Pagamento toma o lugar do detalhe (Esc ou Voltar
// devolvem o detalhe; entregue, o PDV volta à lista).
const receiving = ref(false);
const confirmDelivery = useConfirm();
// O saldo em Pix no balcão (#2897): o QR da cobrança (formato da venda) e onde a
// espera está. O Pix do balcão ainda pagável volta da leitura (`counter_pix`).
const pixProof = ref<POSPaymentResultProjection | null>(null);
const pixStatus = ref<BalancePixStatus>("idle");
const cancelOpen = ref(false);
const rescheduleOpen = ref(false);

// O rascunho do comentário no histórico (o campo é do `OperatorOrderDetail`).
const comment = ref("");
const commentAllowed = computed(() => !!detail.value && canComment(detail.value));
// O atalho do painel leva ao campo do histórico, que mora no fim do detalhe.
const layout = useTemplateRef<HTMLElement>("layout");

// ── A troca do item que falta (#2765) ──
const swapSkus = computed(() => swapSkusFromQuery(route.query.swap));
const swapper = usePosPreorderSwap({ ref: ref_, skus: swapSkus, refresh });
const swapRead = computed(() => (swapSkus.value.length ? swapper.swap.value : null));
const swapItems = computed<PreorderSwapItem[]>(() => swapRead.value?.items ?? []);
const swapPick = ref<{ item: PreorderSwapItem; option: PreorderSwapOption } | null>(null);
const swapDialogOpen = computed({
  get: () => swapPick.value !== null,
  set: (open: boolean) => { if (!open) swapPick.value = null; },
});
// O foco do momento: o primeiro item a trocar, quando a encomenda e a troca chegaram.
const { reveal } = useNextFocus(() => (detail.value ? swapFocus(swapRead.value) : null));

function pickSwap(item: PreorderSwapItem, option: PreorderSwapOption) {
  swapPick.value = { item, option };
}

async function confirmSwap(managerApproval: ManagerApproval | null = null) {
  const pick = swapPick.value;
  if (!pick) return;
  if (!(await swapper.confirm(pick.item, pick.option, managerApproval))) {
    // Recusou (a alternativa deixou de caber, a encomenda mudou): a lista foi relida.
    if (!swapper.managerChallenge.value) swapPick.value = null;
    return;
  }
  swapPick.value = null;
  // O item trocado sai do endereço: o bloco dele some, e recarregar não oferece de novo.
  await router.replace({ query: queryWithoutSwap(route.query, pick.item.sku) as typeof route.query });
}

// Aviso na tela traz o botão que resolve a causa (padrão `alerts`).
const swapAlerts = computed<OperatorScreenAlert[]>(() => {
  if (!swapSkus.value.length) return [];
  if (swapper.failed.value) {
    return [{
      id: "preorder-swap-failed", title: SWAP_LOAD_FAILED, color: "warning", icon: "i-lucide-wifi-off",
      action: { label: SWAP_RETRY, onSelect: () => void swapper.load() },
    }];
  }
  const read = swapRead.value;
  if (!read) return [];
  if (read.refusal) {
    const c = counter.value;
    const redo = !!c && !c.edit.allowed && c.edit.cancel_and_redo && c.cancel.allowed;
    return [{
      id: "preorder-swap-refused", title: read.refusal, color: "info", icon: "i-lucide-info",
      ...(redo ? { action: { label: "Cancelar e refazer", onSelect: () => cancelAndRedo() } } : {}),
    }];
  }
  if (read.items.some((item) => !item.searched)) {
    return [{
      id: "preorder-swap-unsearched", title: swapUnsearchedTitle(read.items), color: "warning", icon: "i-lucide-search-x",
      action: { label: SWAP_RETRY, onSelect: () => void swapper.load() },
    }];
  }
  return [];
});
// A promessa em risco (#2721 item 3): o mesmo fato do Gestor, no topo, com o botão
// que resolve ("Resolver no Gestor"). O Gestor abre na janela certa: instalado, ele
// tem janela própria; na aba, a mesma (quem decide é o kit).
const { attrsFor: crossAppAttrs } = useOperatorAppLink();
function openInOrders(href: string) {
  const attrs = crossAppAttrs(href);
  window.open(href, attrs.target, attrs.rel);
}
const promiseAlerts = computed<OperatorScreenAlert[]>(() => {
  const alert = promiseAlert(detail.value?.promise, openInOrders);
  return alert ? [alert] : [];
});

function goToComment() {
  reveal(() => layout.value?.querySelector<HTMLElement>("[data-order-comment] textarea"), { align: "center" });
}
async function submitComment(note: string) {
  if (await actions.comment(note)) comment.value = "";
}

async function confirmReschedule(choice: { date: string; slot: string; reason: string }) {
  if (await actions.reschedule(choice)) rescheduleOpen.value = false;
}
const cancelChoice = ref({ reasonKey: "", internalNote: "" });
// "Cancelar e refazer": o cancelamento é o de sempre (política e PIN); depois
// dele a venda abre numa comanda comum pré-montada com a encomenda cancelada,
// para o operador ajustar e fechar a venda nova (a nota autorizada não se edita).
const redoAfterCancel = ref(false);

function editOrder() {
  if (!detail.value) return;
  // A edição TROCA a página do detalhe no histórico (e a volta dela troca de novo):
  // a ida e volta não empilha um segundo detalhe, e o "voltar" depois de entregar
  // continua levando à lista de onde o operador veio.
  void navigateTo({ path: "/", query: { edit: detail.value.ref } }, { replace: true });
}

function cancelAndRedo() {
  redoAfterCancel.value = true;
  cancelOpen.value = true;
}

// A ação na base do celular (`OperatorActionBar`): o mesmo gesto principal do painel.
const handOverBar = computed<OperatorActionBarAction | null>(() => {
  const handOver = counter.value?.hand_over;
  if (!handOver?.allowed || !card.value) return null;
  return {
    label: handOverCta(handOver),
    icon: handOver.needs_payment ? "i-lucide-hand-coins" : "i-lucide-package-check",
    disabled: actions.busy.value,
    onSelect: () => void startHandOver(),
  };
});

/**
 * O gesto principal. Com saldo, a tela de Pagamento da venda, com o saldo como
 * total. Já paga, não há dinheiro: uma pergunta, com o que entregar faz com a
 * Cozinha quando ela ainda não deu o pronto.
 */
async function startHandOver() {
  const handOver = counter.value?.hand_over;
  if (!handOver?.allowed || actions.busy.value) return;
  if (handOver.needs_payment) {
    pixProof.value = handOver.counter_pix ?? null;
    receiving.value = true;
    return;
  }
  const customer = card.value ? customerLine(card.value) : "";
  const confirmed = await confirmDelivery({
    tone: "primary",
    title: customer ? `Entregar a encomenda de ${customer}?` : "Entregar a encomenda?",
    description: ["A encomenda já está paga.", handOver.kitchen_notice || ""].filter(Boolean).join(" "),
    confirmLabel: "Entregar",
    cancelLabel: "Voltar",
  });
  if (confirmed) await deliver({});
}

async function deliver(body: HandOverBody, changeQ = 0, pixQ = 0) {
  if (await actions.handOver(body, changeQ, pixQ)) {
    pixProof.value = null;
    receiving.value = false;
    // Entregue: a encomenda sai do balcão, e o PDV volta para o recorte de onde veio.
    goBack();
    return;
  }
  // O cliente acabou de pagar online: o detalhe avisa e oferece só Entregar.
  if (actions.paidOnline.value) receiving.value = false;
}

// A leitura nova diz que não há mais o que receber aqui (outro balcão entregou, a
// encomenda mudou de estado): a tela de Pagamento sai de cena. Com o Pix na tela,
// o saldo zerar é o Pix entrando, e quem conduz é a espera dele.
watch(() => [counter.value?.hand_over.allowed, counter.value?.hand_over.needs_payment] as const, ([allowed, needsPayment]) => {
  if (receiving.value && !pixProof.value && !(allowed && needsPayment)) receiving.value = false;
});

/** O saldo vai em Pix: a cobrança Pix do pedido (ou outra, depois da que venceu). */
async function requestPix() {
  const proof = await actions.startPix();
  if (proof) {
    pixProof.value = proof;
    return;
  }
  // O cliente acabou de pagar online: o detalhe avisa e oferece só Entregar.
  if (actions.paidOnline.value) {
    pixProof.value = null;
    receiving.value = false;
  }
}

/** O Pix entrou: a encomenda está paga, e a entrega é o "Entregar" de sempre. */
async function deliverAfterPix(amountQ: number) {
  await refresh();
  await deliver({}, 0, amountQ);
}

/** Cancelada em outra tela enquanto o Pix esperava: sai do recebimento, sem mandar receber de outra forma. */
async function leaveCancelledOrder() {
  receiving.value = false;
  pixProof.value = null;
  toast.warning(`A encomenda ${ref_.value} foi cancelada. Não receba por ela.`);
  await refresh();
}

// O Pix que não confirmou: o aviso no topo traz o botão que resolve.
const pixAlerts = computed<OperatorScreenAlert[]>(() => (
  receiving.value && pixProof.value && pixStatus.value === "expired"
    ? [{
      id: "preorder-pix-expired",
      title: "O Pix não foi confirmado.",
      description: "Gere outro Pix, ou receba em dinheiro ou cartão: receber cancela este Pix antes.",
      color: "warning",
      icon: "i-lucide-clock-alert",
      action: { label: "Gerar outro Pix", onSelect: () => void requestPix() },
    }]
    : []
));

async function confirmCancel(
  choice: { reasonKey: string; internalNote: string },
  managerApproval: ManagerApproval | null = null,
) {
  cancelChoice.value = choice;
  if (!(await actions.cancel(choice, managerApproval))) return;
  cancelOpen.value = false;
  if (redoAfterCancel.value) {
    redoAfterCancel.value = false;
    const redo = await actions.redo(ref_.value);
    if (!redo) {
      await navigateTo("/");
      return;
    }
    // A mesma régua da tela de venda (`index.vue`): sem turno, ela manda à
    // antesala antes de abrir a comanda.
    const needsOpenShift = requiresOpenShiftForSale(pos.value?.checkout?.capabilities?.cash_management)
      && !pos.value?.has_open_cash_session;
    toast.info(redoNotice(redo.redo, { needsOpenShift }));
    await navigateTo({ path: "/", query: { redo: ref_.value } });
    return;
  }
  // Cancelada, a encomenda sai do detalhe: volta para o recorte da lista.
  goBack();
}

// O PIN do gerente sobe por cima do diálogo de cancelar; assinado, o mesmo
// gesto é repetido com a assinatura e o motivo que já estava escolhido.
function signWithPin(username: string, pin: string) {
  void confirmCancel(cancelChoice.value, { username, pin });
}
function signWithBadge(badge: string) {
  void confirmCancel(cancelChoice.value, { badge });
}

// No celular, a encomenda vem primeiro (cliente, recebimento, quando, produtos: a
// ordem da casa) e os gestos de uso médio moram no ⋮ da linha do chão, com o
// Cancelar separado no fim. O gesto principal é a ação na base. Na mesa e no tablet
// o painel do Balcão segue com todos eles à vista.
const compactOptions = computed<OperatorHeaderAction[]>(() => {
  const c = counter.value;
  if (!c || receiving.value) return [];
  const busy = actions.busy.value;
  const list: OperatorHeaderAction[] = [];
  if (c.reschedule.allowed) {
    list.push({ label: "Reagendar", icon: "i-lucide-calendar-clock", disabled: busy, onSelect: () => { rescheduleOpen.value = true; } });
  }
  list.push({
    label: c.ticket_printed ? "Imprimir 2ª via" : "Imprimir Via Pedido",
    icon: "i-lucide-printer",
    disabled: !!tickets.printingRef.value || !tickets.hasPrinter.value,
    reason: tickets.hasPrinter.value ? undefined : `${tickets.printerUnavailableReason.value} A Via Pedido sai no balcão que tem impressora.`,
    onSelect: () => void printTicket(),
  });
  if (c.edit.allowed) {
    list.push({ label: "Editar encomenda", icon: "i-lucide-pencil", disabled: busy, onSelect: () => void editOrder() });
  } else if (c.edit.cancel_and_redo && c.cancel.allowed) {
    list.push({ label: "Cancelar e refazer", icon: "i-lucide-rotate-ccw", disabled: busy, reason: c.edit.block_reason || undefined, onSelect: () => void cancelAndRedo() });
  }
  if (commentAllowed.value) {
    list.push({ label: "Comentar no histórico", icon: "i-lucide-message-square-plus", onSelect: () => goToComment() });
  }
  if (c.cancel.allowed) {
    list.push({
      label: "Cancelar encomenda",
      icon: "i-lucide-x",
      color: "error",
      disabled: busy,
      onSelect: () => { redoAfterCancel.value = false; cancelOpen.value = true; },
    });
  }
  return list;
});

// A volta respeita de onde o operador veio: o recorte da lista (modo, data,
// filtros) mora na URL dela — `?back=` ou o histórico —, e só sem nenhum dos
// dois a volta é a casa da seção.
function goBack() {
  if (receiving.value) {
    pixProof.value = null;
    receiving.value = false;
    return;
  }
  const target = preorderBackTarget(route.query.back);
  if (target) void navigateTo(target);
  else if (import.meta.client && window.history.length > 1) window.history.back();
  else void navigateTo(PREORDERS_HOME);
}
</script>

<template>
  <PosPreordersShell
    :pos="pos"
    :pending="posPending || pending"
    :title="`Encomenda ${ref_}`"
    wide
    :fill="receiving"
    :compact-options="compactOptions"
    :alerts="receiving ? pixAlerts : [...swapAlerts, ...promiseAlerts]"
    @refresh="refreshPos(); refresh(); swapper.load()"
  >
    <!-- Celular: o voltar e a encomenda aberta na linha do chão (a identidade do
         registro nunca some). -->
    <template #compact-lead>
      <NuxtButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-arrow-left"
        square
        class="size-11 shrink-0 justify-center"
        :aria-label="receiving ? 'Voltar à encomenda' : 'Voltar às encomendas'"
        data-compact-back
        @click="goBack"
      />
    </template>
    <template #compact-identity>
      <p class="min-w-0 leading-tight" data-compact-identity-preorder>
        <span class="block text-xs text-muted">Encomenda</span>
        <span class="block break-all font-semibold">{{ ref_ }}</span>
      </p>
    </template>
    <!-- RECEBENDO O SALDO: a tela de Pagamento da venda, inteira, no lugar do
         detalhe. O voltar devolve o detalhe; Esc também. -->
    <template v-if="receiving && detail && counter && card">
      <div class="max-md:hidden">
        <NuxtButton
          color="neutral"
          variant="ghost"
          icon="i-lucide-arrow-left"
          label="Voltar à encomenda"
          data-preorder-balance-back
          @click="goBack"
        />
      </div>
      <PosPreorderBalancePayment
        class="md:min-h-0 md:flex-1"
        :detail="detail"
        :pos="pos"
        :busy="actions.busy.value"
        :operator-name="activeOperator?.name || ''"
        :pix-proof="pixProof"
        @back="goBack"
        @submit="deliver"
        @pix="requestPix"
        @pix-paid="deliverAfterPix"
        @pix-leave="pixProof = null"
        @order-cancelled="leaveCancelledOrder"
        @pix-status="(status: BalancePixStatus) => { pixStatus = status; }"
      />
    </template>
    <div v-else class="mx-auto grid w-full max-w-3xl gap-4 lg:max-w-6xl">
      <div class="max-md:hidden">
        <NuxtButton
          color="neutral"
          variant="ghost"
          icon="i-lucide-arrow-left"
          label="Voltar"
          data-preorder-back
          @click="goBack"
        />
      </div>

      <OperatorScreenState v-if="!detail && !error" state="loading" what="a encomenda" />

      <OperatorScreenState
        v-else-if="notFound"
        state="empty"
        icon="i-lucide-search-x"
        :title="`O pedido ${ref_} não é uma encomenda: não existe, foi cancelado ou foi venda de Balcão.`"
        data-preorder-not-found
      >
        <template #actions>
          <NuxtButton color="neutral" variant="outline" label="Procurar outra encomenda" :to="PREORDERS_HOME" />
        </template>
      </OperatorScreenState>

      <OperatorScreenState
        v-else-if="error"
        state="error"
        what="a encomenda"
        :description="httpErrorRetryMessage(error)"
        @retry="refresh()"
      />

      <template v-else-if="detail && counter && card">
        <!-- Uma árvore só: em tela larga o painel do Balcão fica à direita e FIXO (o
             saldo e os gestos à vista enquanto se conferem os itens); em tela
             estreita ele vem primeiro, e o saldo é a primeira coisa da tela. -->
        <div ref="layout" class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_23rem] lg:items-start" data-preorder-layout>
          <aside
            class="grid gap-3 rounded-lg bg-default p-4 ring ring-default lg:sticky lg:top-6 lg:col-start-2 lg:row-start-1"
            aria-label="Balcão"
            data-preorder-counter-panel
          >
            <!-- QUEM e QUANTO: o que o balcão lê primeiro ("vim buscar a encomenda
                 da Ana"). O número da encomenda é o título da tela. -->
            <header class="grid min-w-0 gap-1" data-preorder-detail>
              <h2 class="break-words text-lg font-semibold">{{ customerLine(card) }}</h2>
              <p class="flex flex-wrap items-center gap-2">
                <!-- A mesma régua da linha da lista: a etiqueta só quando diz o que o
                     saldo não diz (Pronto, Saiu para entrega, Entregue). "A pagar",
                     "Pago", "Na conta da casa" e "Conferir pagamento" já estão na linha
                     do saldo ao lado. -->
                <span
                  v-if="rowShowsSituation(card.situation)"
                  class="rounded-md border px-2 py-0.5 text-sm font-medium"
                  :class="toneBadge(situationTone(card.situation))"
                  data-preorder-situation
                >{{ card.situation_label }}</span>
                <span class="text-xl font-semibold tabular-nums" data-preorder-money>{{ moneyLine(card) }}</span>
              </p>
            </header>

            <!-- O2: o próprio botão de entregar, abaixo -->
            <NuxtAlert
              v-if="actions.paidOnline.value && counter.hand_over.allowed && !counter.hand_over.needs_payment"
              color="warning"
              variant="subtle"
              icon="i-lucide-badge-check"
              :title="actions.paidOnline.value"
              role="status"
              data-preorder-paid-online
            />

            <!-- O GESTO PRINCIPAL ocupa a largura na mesa; no celular ele é a ação na
                 base (o `#footer`, abaixo). Quando não pode, a tela diz por quê. -->
            <NuxtButton
              v-if="counter.hand_over.allowed"
              size="xl"
              block
              class="max-lg:hidden"
              :icon="counter.hand_over.needs_payment ? 'i-lucide-hand-coins' : 'i-lucide-package-check'"
              :label="handOverCta(counter.hand_over)"
              :disabled="actions.busy.value"
              data-preorder-hand-over
              @click="startHandOver"
            />
            <NuxtAlert
              v-else-if="card.situation !== 'delivered' && showsDeliveryExitNotice(card, detail.courier)"
              color="info"
              variant="subtle"
              icon="i-lucide-info"
              :title="counter.hand_over.block_reason"
              data-preorder-hand-over-blocked
            />

            <NuxtButton
              v-if="card.fulfillment_type === 'delivery' && card.payment_state === 'to_receive' && ordersUrl"
              :to="ordersUrl"
              external
              variant="outline"
              icon="i-lucide-arrow-up-right"
              label="Conferir recebimento no Gestor"
              data-preorder-payment-manager
            />

            <!-- O ENTREGADOR (TaOn), na encomenda de entrega da casa: o estado da
                 corrida, Chamar, Cancelar a corrida e Entregador voltou, com o bloco e as
                 ações do Gestor (dono, 13/10 e 14/10). -->
            <PosCourierPanel
              v-if="courierPanelVisible(detail.courier)"
              :courier="detail.courier!"
              :card="card"
              :busy="actions.busy.value"
              :dispatch-action="detailAction(detail, 'courier-dispatch')"
              :dispatch-again-action="detailAction(detail, 'courier-dispatch-again')"
              :cancel-action="detailAction(detail, 'courier-cancel')"
              :back-action="detailAction(detail, 'courier-back')"
              :return-lines="detail.courier_return_lines"
              :equipment-options="detail.equipment_options"
              @dispatch="actions.courierDispatch"
              @dispatch-again="actions.courierDispatchAgain"
              @cancel="actions.courierCancel"
              @back="actions.courierBack"
            />

            <!-- Os gestos de uso médio, lado a lado e menores que o principal: cada um
                 na largura do próprio rótulo, e o que não cabe desce de linha. -->
            <div class="flex flex-wrap gap-2 max-md:hidden" data-preorder-actions>
              <NuxtButton
                v-if="counter.reschedule.allowed"
                color="neutral"
                variant="outline"
                class="min-h-11 flex-auto justify-center"
                icon="i-lucide-calendar-clock"
                label="Reagendar"
                :disabled="actions.busy.value"
                data-preorder-reschedule
                @click="rescheduleOpen = true"
              />
              <!-- A Via Pedido individual: a mesma impressão da Via Pedido – painel.
                   Já saiu uma vez: o papel sai carimbado "2ª via" pelo servidor
                   (`_stamp_first_print`), e o botão diz o mesmo (dono, 03/10). -->
              <NuxtButton
                color="neutral"
                variant="outline"
                class="min-h-11 flex-auto justify-center"
                icon="i-lucide-printer"
                :label="counter.ticket_printed ? 'Imprimir 2ª via' : 'Imprimir Via Pedido'"
                :disabled="!!tickets.printingRef.value"
                :loading="tickets.printingRef.value === ref_"
                data-preorder-print
                @click="printTicket"
              />
              <NuxtButton
                v-if="counter.edit.allowed"
                color="neutral"
                variant="outline"
                class="min-h-11 flex-auto justify-center"
                icon="i-lucide-pencil"
                label="Editar encomenda"
                :disabled="actions.busy.value"
                data-preorder-edit
                @click="editOrder"
              />
              <NuxtButton
                v-else-if="counter.edit.cancel_and_redo && counter.cancel.allowed"
                color="neutral"
                variant="outline"
                class="min-h-11 flex-auto justify-center"
                icon="i-lucide-rotate-ccw"
                label="Cancelar e refazer"
                :disabled="actions.busy.value"
                data-preorder-cancel-and-redo
                @click="cancelAndRedo"
              />
            </div>
            <p
              v-if="!counter.edit.allowed && counter.edit.cancel_and_redo && counter.cancel.allowed"
              class="text-sm text-muted max-md:hidden"
              data-preorder-edit-blocked
            >{{ counter.edit.block_reason }}</p>
            <p v-if="!tickets.hasPrinter.value" class="text-sm text-muted max-md:hidden">
              {{ tickets.printerUnavailableReason.value }} A Via Pedido sai no balcão que tem impressora.
            </p>

            <!-- Comentar: atalho para o campo do histórico (o campo é do kit, e só
                 existe quando o servidor oferece a ação). -->
            <NuxtButton
              v-if="commentAllowed"
              color="neutral"
              variant="ghost"
              block
              class="min-h-11 justify-start max-md:hidden"
              icon="i-lucide-message-square-plus"
              label="Comentar no histórico"
              data-preorder-comment-shortcut
              @click="goToComment"
            />

            <!-- CANCELAR fica separado, no pé, e sem destaque maior que o gesto seguro. -->
            <div v-if="counter.cancel.allowed" class="border-t border-default pt-3 max-md:hidden" data-preorder-cancel-zone>
              <NuxtButton
                color="error"
                variant="ghost"
                block
                class="min-h-11 justify-start"
                icon="i-lucide-x"
                label="Cancelar encomenda"
                :disabled="actions.busy.value"
                data-preorder-cancel
                @click="redoAfterCancel = false; cancelOpen = true"
              />
            </div>
          </aside>

          <div class="grid min-w-0 gap-4 lg:col-start-1 lg:row-start-1" data-preorder-main>
            <PosPreorderSwap
              v-if="swapItems.length"
              :items="swapItems"
              :busy="swapper.busy.value || actions.busy.value"
              :can-reschedule="counter.reschedule.allowed"
              @pick="pickSwap"
              @reschedule="rescheduleOpen = true"
            />
            <OperatorOrderDetail
              v-model:comment="comment"
              class="min-w-0"
              :order="detail"
              :busy="actions.busy.value"
              :show-status="false"
              @comment="submitComment"
            />
          </div>
        </div>

        <PosPreorderRescheduleDialog
          v-model:open="rescheduleOpen"
          :customer-name="customerLine(card)"
          :current-date="counter.reschedule.date"
          :current-slot="counter.reschedule.slot"
          :skus="counter.reschedule.skus"
          :busy="actions.busy.value"
          @confirm="confirmReschedule"
        />
        <PosPreorderCancelDialog
          v-model:open="cancelOpen"
          :customer-name="customerLine(card)"
          :requires-approval="counter.cancel.requires_approval"
          :money-effect="detail.cancel_money_effect || ''"
          :cancel-reasons="detail.cancel_reasons"
          :busy="actions.busy.value"
          @confirm="(choice: { reasonKey: string; internalNote: string }) => confirmCancel(choice)"
        />
        <!-- P1-6: o gerente assina VENDO O VALOR. A frase do dinheiro é a do
             servidor (`cancel_money_effect`, a mesma do Gestor): quanto volta e por
             onde ("R$ 93,00 em dinheiro ficam a devolver no caixa."). -->
        <OperatorManagerAuth
          :open="!!actions.managerChallenge.value"
          action="cancel_order"
          :detail="detail.cancel_money_effect || ''"
          :operator-name="activeOperator?.name || ''"
          :managers="detail.managers"
          :busy="actions.busy.value"
          :error="actions.managerChallenge.value?.code === 'manager_approval_invalid' ? actions.managerChallenge.value.message : ''"
          @update:open="(isOpen: boolean) => { if (!isOpen) actions.dismissManagerChallenge(); }"
          @authorize="signWithPin"
          @authorize-badge="signWithBadge"
        />
        <PosPreorderSwapDialog
          v-model:open="swapDialogOpen"
          :item="swapPick?.item ?? null"
          :option="swapPick?.option ?? null"
          :busy="swapper.busy.value"
          @confirm="confirmSwap()"
        />
        <OperatorManagerAuth
          :open="!!swapper.managerChallenge.value"
          action="order_edit_refund"
          :amount-q="swapPick?.option.refund_q || null"
          :operator-name="activeOperator?.name || ''"
          :managers="detail.managers"
          :busy="swapper.busy.value"
          :error="swapper.managerChallenge.value?.code === 'manager_approval_invalid' ? swapper.managerChallenge.value.message : ''"
          @update:open="(isOpen: boolean) => { if (!isOpen) swapper.dismissManagerChallenge(); }"
          @authorize="(username: string, pin: string) => confirmSwap({ username, pin })"
          @authorize-badge="(badge: string) => confirmSwap({ badge })"
        />
      </template>
    </div>

    <!-- CELULAR: o gesto principal na base, ao alcance do polegar (a mesa o tem no
         painel do Balcão). -->
    <template v-if="handOverBar && !receiving" #footer>
      <OperatorActionBar
        :action="handOverBar"
        :context-label="card ? customerLine(card) : ''"
        :context-value="card ? moneyLine(card) : ''"
        label="Entregar a encomenda"
        data-preorder-hand-over-bar
      />
    </template>
  </PosPreordersShell>
</template>
