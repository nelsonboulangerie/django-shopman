<script setup lang="ts">
// Um cartão de pedido no painel, no desenho da prévia v4 (UX-KIT-V2,
// `docs/plans/suite-ux-v2/fontes/v4/gestor-colunas4.html` e `gestor-fila4.html`):
//
//   código grande + nome                         selo do estado · tempo
//   etiquetas cheias (Retirada · 3 itens …)
//   itens
//   andamento numa frase, sem barra ("Baguete: O lote de hoje não começou. Fica pronto às 12h.")
//   "Pronto pela Cozinha · desfazer" (a última estação fechou o pedido)
//   bloqueio escrito no cartão
//   pagamento ······························ total
//   [ botão largo com o verbo e o nome: "Entregar a Ana" ]  [⋯]
//
// O que a v4 não mostra no cartão fica a um toque: atribuir ("Atender") e a seleção em
// lote moram no ⋯ do cartão (e no toque longo); o detalhe abre pelo código. Nenhuma
// ação saiu: só mudou de lugar. O cor do estado é funcional; o resto é neutro.
import type { ButtonProps } from "#ui/types";
import type { OrderCardProjection } from "~/types/orders";
import {
  cardActionRefusal,
  cardAffordances,
  withCourierCall,
  cardAuthorizationNotice,
  cardClock,
  cardSeal,
  ifoodAcceptNotice,
  joinFacts,
  onRoadLine,
  packLabel,
  paymentAlert,
  paymentLabel,
  splitRef,
  kitchenWait,
  kitchenWaiting,
  productionLines,
  schedulePromise,
  undoLine,
  type AffordanceRef,
  type Tone,
} from "~/presentation/board";
import { computed, onBeforeUnmount, ref } from "vue";
import { danfeLine } from "~/presentation/danfe";
import { COURIER_CALL_HASH, courierReminderLine } from "~/presentation/courier";
import { kitchenChips } from "~/presentation/kitchen";
import { cardCheckBadge } from "~/presentation/volumeCheck";
import { blockPillLabel, cardFooter } from "~/presentation/cardBlocks";
import {
  blockWaits,
  promiseRisk,
  type PromiseExit,
} from "~/presentation/orderPromise";
import { orderFocusKey } from "~/presentation/promiseAlert";
import OrderCardActions from "./OrderCardActions.vue";
import OrderCardExpand from "./OrderCardExpand.vue";
import OrderCardNotices from "./OrderCardNotices.vue";

// ``canOpen``: falso para quem só expede; o detalhe do pedido e o "Atender" são de quem
// gerencia. ``selecting``: o modo de seleção em lote está ligado e o cartão mostra a
// caixa. ``next``: o primeiro da Saída a sair (selo "Próximo" e moldura).
const props = withDefaults(
  defineProps<{
    card: OrderCardProjection;
    busy?: boolean;
    error?: string;
    selected?: boolean;
    selecting?: boolean;
    next?: boolean;
    danfePrinting?: boolean;
    canOpen?: boolean;
    /** Celular (G17): o Recusar mora no deslize do cartão; a ação principal fica larga. */
    swipeReject?: boolean;
    /** O Painel da mesa (D, dono 13/11/2026, prévia `gestor-d`): o cartão enxuto, em
     *  quatro linhas (código, selo e valor; quem; itens; o gesto e o ⋮). O que é
     *  exceção (avisos, erro, desfazer, DANFE) só aparece quando existe. */
    compact?: boolean;
    /** Pronto de entrega que dá para chamar agora (#2876): o gesto é "Chamar entregador". */
    callCourier?: boolean;
  }>(),
  { canOpen: true },
);
const emit = defineEmits<{
  (e: "action", ref: AffordanceRef): void;
  (
    e:
      | "dismiss-error"
      | "toggle-select"
      | "toggle-assign"
      | "print-danfe"
      | "select-mode",
  ): void;
  (e: "station-ready" | "station-reprint", stationRef: string): void;
  (e: "station-recall" | "volumes", value: number): void;
}>();

// O cartão expandido (OrderCardExpand): aberto, todo `truncate` de dentro dele quebra a
// linha. Uma regra no cartão, sem lista de campos: texto novo já nasce coberto.
const expanded = ref(false);
const EXPANDED =
  "[&_.truncate]:overflow-visible [&_.truncate]:text-clip [&_.truncate]:whitespace-normal [&_.truncate]:wrap-anywhere";

const code = computed(() => splitRef(props.card.ref));
const pack = computed(() => packLabel(props.card));
// A conferência das sacolas (P1-13), só depois da primeira bipada.
const checkBadge = computed(() => cardCheckBadge(props.card));
const nowMs = useNowTick(() => props.card.server_now_iso);
const clock = computed(() => cardClock(props.card, nowMs.value));
const seal = computed(() => cardSeal(props.card, { next: props.next }));

// A Cozinha neste pedido: quem ainda falta, o "Pronto" da estação sem tela e o
// "Voltar para…" no menu do pedido.
const kitchenMissing = computed(() => kitchenWaiting(props.card.kitchen));
const attentionStations = computed(() =>
  kitchenChips(props.card.kitchen).filter(
    (chip) => chip.canMarkReady || chip.tone === "alert" || chip.cancelledNote,
  ),
);

const onRoad = computed(() => onRoadLine(props.card));
const affordances = computed(() =>
  withCourierCall(cardAffordances(props.card), Boolean(props.callCourier)),
);
const primary = computed(
  () =>
    affordances.value.find((a) => a.priority === "primary" || a.disabled) ??
    null,
);
const secondary = computed(() =>
  affordances.value.filter(
    (a) => a !== primary.value && !(props.swipeReject && a.ref === "reject"),
  ),
);
// O nome do gesto é o do servidor (o rótulo da ação): "Entregar a Ana", "Despachar M09",
// "Iniciar preparo". O mesmo no Painel, na Tabela e no detalhe (WP-G09).
const primaryLabel = computed(() => primary.value?.label ?? "");
// Quem e por onde chegou: "Clara Teste · Loja online". Sem canal, só o nome: nada de
// traço no lugar do que não se sabe.
const who = computed(() =>
  joinFacts(props.card.customer_name || "Sem cliente", props.card.channel_name),
);
// A estação ainda trabalha e o "Marcar pronto" mora no menu: o lugar do botão diz o que
// se espera ("Aguardando Café"), sem ser botão.
const waitingFor = computed(() => (primary.value ? "" : kitchenMissing.value));
// O andamento do pedido: uma frase por coisa que ele espera, nunca barra (dono,
// 02/11/2026: barras de cores e tamanhos diferentes não diziam a que se referiam).
// A Cozinha só entra aqui quando o botão do pedido não diz o "Aguardando".
const progressLines = computed(() => [
  ...productionLines(props.card).map((line) => ({
    key: line.ref,
    icon: "lucide:factory",
    text: line.text,
  })),
  ...(primary.value && kitchenMissing.value
    ? [{ key: "kitchen", icon: "lucide:chef-hat", text: `Aguardando ${kitchenMissing.value}` }]
    : []),
]);

// Pagamento: o tom vem da projeção. Dinheiro não é "pago" nem "devendo".
const paymentColor = computed<"warning" | "error" | "success" | "neutral">(
  () => {
    const tone = props.card.payment_tone as Tone;
    if (tone === "warning") return "warning";
    if (tone === "danger") return "error";
    if (tone === "success") return "success";
    return "neutral";
  },
);
const paymentIcon = computed(() => {
  if (!props.card.payment_method) return "lucide:circle-help";
  return (
    {
      // A ampulheta é de quem ESPERA o pagamento. O aviso de um pagamento que já
      // fechou (o simulado, sem dinheiro) leva o mesmo sinal do cartão enxuto.
      warning: props.card.payment_pending
        ? "lucide:hourglass"
        : "lucide:circle-alert",
      danger: "lucide:alert-triangle",
      success: "lucide:check",
      neutral: "lucide:banknote",
    }[props.card.payment_tone] || "lucide:banknote"
  );
});

// A frase do pagamento é a do servidor: o meio e a situação ("Pix · Pago", "Cartão ·
// Cobrança recusada"). No cartão enxuto, que não tem a linha do pagamento, ela só
// aparece quando pede um olhar (`paymentAlert`).
const payment = computed(() => paymentLabel(props.card));
const payAlert = computed(() => paymentAlert(props.card));

const danfe = computed(() => danfeLine(props.card));
// "O sistema fez · desfazer": o pronto que veio da Cozinha, ou a saída tocada ainda na
// janela. O fato fica à vista; o gesto só enquanto o prazo corre.
const undo = computed(() => undoLine(props.card, nowMs.value));
const handoff = computed(() =>
  undo.value?.kind === "handoff" ? undo.value : null,
);
// Toque longo liga a seleção em lote (como no celular de qualquer lista).
let pressTimer: ReturnType<typeof setTimeout> | null = null;
function pressStart(event: PointerEvent) {
  if (props.selecting || event.button > 0) return;
  if ((event.target as HTMLElement).closest("button, a, input, textarea"))
    return;
  // Toque longo liga a seleção em lote em qualquer coluna.
  pressTimer = setTimeout(() => {
    pressTimer = null;
    emit("select-mode");
  }, 550);
}
function pressEnd() {
  if (pressTimer) clearTimeout(pressTimer);
  pressTimer = null;
}
onBeforeUnmount(pressEnd);

/** Um aviso do pedido, compacto: a pílula no cartão e o Alert inteiro no Popover. */
export interface CardNotice {
  key: string;
  color: "error" | "warning" | "info";
  icon: string;
  /** Rótulo curto da pílula. */
  label: string;
  title: string;
  description?: string;
  actions?: ButtonProps[];
  /** Os fatos do aviso, um por linha, no lugar da descrição (o item e o porquê). */
  lines?: Array<{ key: string; label: string; detail?: string; suggestions?: string[] }>;
  /** O que fazer agora, numa frase do servidor, escrito sob as linhas. */
  nextStep?: string;
  /** Por que uma saída do aviso não pode agora, escrito sob as linhas. */
  notes?: string[];
  /** As saídas da promessa em risco, no lugar de `actions`. */
  exits?: PromiseExit[];
  /** "Resolver" foi tocado: abre o diálogo das escolhas deste pedido. */
  onResolve?: () => void;
  /** O código curto do pedido, para o nome acessível das saídas. */
  code?: string;
  /** Ganchos de teste no Alert do Popover. */
  attrs?: Record<string, string>;
}

// Os avisos longos (DANFE, NFC-e, iFood, bloqueio, papel da cozinha) deixam o cartão
// alto demais (dono, 07/10/2026): no cartão fica a pílula com a cor e o nome; o texto
// e a ação abrem no Popover, a um toque.
const notices = computed<CardNotice[]>(() => {
  const out: CardNotice[] = [];
  const card = props.card;
  if (card.test_order_notice)
    out.push({
      key: "test-order",
      color: "warning",
      icon: "i-lucide-flask-conical",
      label: "Pedido de teste",
      title: card.test_order_label || "Pedido de teste",
      description: card.test_order_notice,
      attrs: { "data-test-order-notice": "" },
    });
  if (handoff.value) return out;
  // O aceite saiu daqui e não chegou ao iFood: a cozinha trabalha e o iFood cancela
  // no prazo dele (o mesmo do canto do cartão). Vermelho, com o reenvio no aviso.
  const ifoodAccept = ifoodAcceptNotice(card, nowMs.value);
  if (ifoodAccept)
    out.push({
      key: "ifood-accept",
      color: "error",
      icon: "i-lucide-send",
      label: ifoodAccept.label,
      title: ifoodAccept.title,
      description: ifoodAccept.description,
      actions: ifoodAccept.action
        ? [
            action(
              {
                icon: "i-lucide-refresh-cw",
                label: ifoodAccept.action.label,
                disabled: props.busy || !ifoodAccept.action.enabled,
                onClick: () => emit("action", "ifood_accept_retry"),
              },
              {
                "aria-label": `${ifoodAccept.action.label}: enviar o aceite do pedido ${code.value.code} ao iFood`,
                ...(ifoodAccept.action.reason
                  ? { title: ifoodAccept.action.reason }
                  : {}),
                "data-ifood-accept-retry": "",
              },
            ),
          ]
        : [],
      attrs: { "data-ifood-accept": "" },
    });
  // Cartão autorizado esperando aceite: a reserva vence no Stripe. O aviso traz o
  // prazo e os dois gestos que o resolvem, na cor do aviso (D8).
  const cardAuth = cardAuthorizationNotice(
    card.card_authorization_expires_iso,
    nowMs.value,
  );
  if (cardAuth) {
    const accept = affordances.value.find((a) => a.ref === "confirm");
    const reject = affordances.value.find((a) => a.ref === "reject");
    out.push({
      key: "card-authorization",
      color: cardAuth.tone,
      icon: "i-lucide-credit-card",
      label: cardAuth.label,
      title: cardAuth.title,
      description: cardAuth.description,
      actions: cardAuth.expired
        ? undefined
        : [
            accept &&
              action(
                {
                  label: "Aceitar",
                  icon: "i-lucide-check",
                  disabled: props.busy || accept.disabled,
                  onClick: () => emit("action", "confirm"),
                },
                { "data-card-authorization-accept": "" },
              ),
            reject &&
              action(
                {
                  label: "Recusar",
                  icon: "i-lucide-x",
                  disabled: props.busy || reject.disabled,
                  onClick: () => emit("action", "reject"),
                },
                { "data-card-authorization-reject": "" },
              ),
          ].filter((a): a is ButtonProps => Boolean(a)),
      attrs: { "data-card-authorization": "" },
    });
  }
  // Promessa em risco (WP-G08): um item do pedido ficou sem lastro (o lote foi
  // cancelado, fechou com menos, atrasou). O servidor diz o item, o porquê, o que
  // fazer agora e as saídas, com a recomendada marcada: "Resolver" sobe para a página,
  // que abre o diálogo das escolhas (um só por tela), e "Abrir a Produção" é atalho.
  const risk = promiseRisk(card);
  if (risk)
    out.push({
      key: "promise",
      color: "error",
      icon: "i-lucide-package-x",
      label: risk.label,
      title: risk.label,
      lines: risk.items,
      nextStep: risk.nextStep,
      notes: risk.blockedReasons,
      exits: risk.exits,
      onResolve: () => emit("action", "resolve_promise"),
      code: code.value.code,
      attrs: { "data-promise-risk": "" },
    });
  // Lembrete temporário (até a chamada antecipada aprender): entrega da casa em
  // preparo há X min sem entregador chamado. O "Chamar entregador" abre o pedido
  // com a confirmação armada (a corrida é paga: a pergunta vem antes).
  const reminder = courierReminderLine(card.courier_reminder, nowMs.value);
  if (reminder)
    out.push({
      key: "courier-reminder",
      color: "warning",
      icon: "i-lucide-bike",
      label: "Chamar entregador?",
      title: reminder,
      actions: [
        action(
          {
            label: "Chamar entregador",
            icon: "i-lucide-send",
            to: `/${card.ref}${COURIER_CALL_HASH}`,
          },
          { "data-courier-reminder-call": "" },
        ),
        action(
          {
            label: "Dispensar",
            disabled: props.busy || Boolean(dismissRefusal.value),
            onClick: () => emit("action", "dismiss_courier_reminder"),
          },
          {
            "aria-label": `Dispensar o lembrete do pedido ${code.value.code}`,
            "data-courier-reminder-dismiss": "",
            ...(dismissRefusal.value ? { title: dismissRefusal.value } : {}),
          },
        ),
      ],
      attrs: { "data-courier-reminder": "" },
    });
  if (card.advance_block_reason)
    out.push({
      key: "block",
      color: seal.value.tone === "error" ? "error" : "info",
      // Quem espera algo que anda sozinho não está travado por um problema: ampulheta.
      icon: blockWaits(card) ? "i-lucide-hourglass" : "i-lucide-lock",
      // A pílula diz o fato, pelo nome do bloqueio; sem nome do servidor, pergunta
      // (laudo do Gestor, P2-16).
      label: blockPillLabel(card.advance_block_label),
      // O nome do bloqueio primeiro ("Pix expirado"), o porquê embaixo: só os
      // horários ("gerado às 05:51 · expirou às 05:57") não diziam o que trava.
      // O mesmo par do aviso de bloqueio do detalhe.
      title: card.advance_block_label?.replace(/…$/, "") || "Bloqueado",
      description: card.advance_block_reason,
      // Pix ou link vencido nunca destrava sozinho: o próximo passo vem pronto.
      // O detalhe abre o cancelar com "Pagamento não confirmado" já marcado. Com
      // telefone, "Chamar no WhatsApp" abre a conversa direto, sem escrever o número no
      // cartão (decisão do dono, #2434: só no pedido que pede ação).
      actions: card.payment_lapsed
        ? [
            action(
              {
                label: "Cancelar pedido",
                icon: "i-lucide-ban",
                to: `/${card.ref}#cancel-unpaid`,
              },
              { "data-cancel-unpaid": "" },
            ),
            ...(card.customer_whatsapp_url
              ? [
                  action(
                    {
                      label: "Chamar no WhatsApp",
                      icon: "i-lucide-message-circle",
                      to: card.customer_whatsapp_url,
                      external: true,
                      target: "_blank",
                    },
                    { "data-call-customer": "", rel: "noopener noreferrer" },
                  ),
                ]
              : []),
          ]
        : undefined,
      attrs: { "data-advance-block": "" },
    });
  for (const chip of attentionStations.value)
    out.push({
      key: `station-${chip.ref}`,
      color: chip.tone === "alert" ? "error" : "info",
      icon: nuxtIcon(chip.icon),
      label: chip.station,
      title: chip.station,
      description: `${chip.detail}${chip.cancelledNote ? ` · ${chip.cancelledNote}` : ""}`,
      actions:
        chip.canMarkReady || chip.canReprint
          ? [
              ...(chip.canReprint
                ? [
                    action(
                      {
                        icon: "i-lucide-printer",
                        label: "Reimprimir",
                        disabled: props.busy || Boolean(reprintRefusal.value),
                        onClick: () => emit("station-reprint", chip.ref),
                      },
                      {
                        "aria-label": `Reimprimir o papel de ${chip.station} do pedido ${code.value.code}`,
                        "data-kitchen-reprint": "",
                        ...(reprintRefusal.value
                          ? { title: reprintRefusal.value }
                          : {}),
                      },
                    ),
                  ]
                : []),
              ...(chip.canMarkReady
                ? [
                    action(
                      {
                        icon: "i-lucide-check",
                        label: `Pronto de ${chip.station}`,
                        disabled: props.busy || Boolean(readyRefusal.value),
                        onClick: () => emit("station-ready", chip.ref),
                      },
                      {
                        "aria-label": `Pronto de ${chip.station} no pedido ${code.value.code}`,
                        "data-kitchen-ready": "",
                        ...(readyRefusal.value
                          ? { title: readyRefusal.value }
                          : {}),
                      },
                    ),
                  ]
                : []),
            ]
          : undefined,
      attrs: { "data-kitchen-attention": "" },
    });
  if (danfe.value?.attention)
    out.push({
      key: "danfe",
      color: "warning",
      icon: "i-lucide-receipt",
      label: "DANFE não impressa",
      title: danfe.value.status,
      description: danfe.value.problem || undefined,
      actions: [
        action(
          {
            label:
              props.danfePrinting || danfe.value.sending
                ? "Imprimindo…"
                : danfe.value.action,
            icon: "i-lucide-printer",
            disabled: props.danfePrinting || danfe.value.sending,
            onClick: () => emit("print-danfe"),
          },
          { "data-danfe-print": "" },
        ),
      ],
      attrs: { "data-danfe": "", "data-danfe-attention": "" },
    });
  if (card.fiscal_status === "failed")
    out.push({
      key: "fiscal",
      color: "warning",
      icon: "i-lucide-file-x",
      label: "NFC-e não autorizada",
      title: "NFC-e não autorizada",
      description: "O pedido tem o Reprocessar NFC-e.",
      actions: [
        action(
          {
            // O botão só abre o pedido, e diz que abre (P2-13): o reprocessar é
            // gesto do detalhe, e só lá o botão leva esse verbo.
            label: "Abrir o pedido",
            to: `/${card.ref}`,
          },
          { "data-fiscal-failed-open": "" },
        ),
      ],
      attrs: { "data-fiscal-failed": "" },
    });
  if (card.ifood_negotiations?.length)
    out.push({
      key: "negotiation",
      color: "warning",
      icon: "i-lucide-message-square-warning",
      label: "Negociação iFood",
      title: "Negociação iFood",
      description: "O iFood espera resposta dentro do prazo.",
      actions: [
        action(
          {
            label: "Abrir solicitação",
            to: `/${card.ref}#ifood-negotiations`,
          },
          { "data-ifood-negotiation-link": "" },
        ),
      ],
      attrs: { "data-ifood-negotiation": "" },
    });
  if (card.ifood_cancellation_notice)
    out.push({
      key: "ifood-cancellation",
      color: "warning",
      icon: "i-lucide-circle-x",
      label: "Cancelamento no iFood",
      title: card.ifood_cancellation_notice,
      attrs: { "data-ifood-cancellation": "" },
    });
  if (card.ifood_remote_ahead_label)
    out.push({
      key: "ifood-ahead",
      color: "info",
      icon: "i-lucide-info",
      label: "iFood à frente",
      title: card.ifood_remote_ahead_label,
      attrs: { "data-ifood-remote-ahead": "" },
    });
  return out;
});

// O rodapé sem botão nenhum (o avanço travado que só repetiria a pílula saiu, WP-G06):
// o ⋮ não fica sozinho numa linha. As pílulas de aviso descem para a linha dele.
const noticesBesideMenu = computed(
  () =>
    notices.value.length > 0 &&
    cardFooter({
      primary: primary.value,
      primaryLabel: primaryLabel.value,
      secondary: secondary.value,
      blockLabel: props.card.advance_block_label,
      blockAnnounced: Boolean(props.card.advance_block_reason),
      handoff: Boolean(handoff.value),
      waitingFor: waitingFor.value,
    }).empty,
);

// O "Reimprimir" (DEV-2026-1387), o "Pronto" da estação e o "Dispensar" do lembrete
// (DEV-2026-1398) são ações do pedido: quem a porta recusaria recebe o botão
// desligado, com o porquê da projeção, nunca a recusa depois do toque.
const reprintRefusal = computed(() =>
  cardActionRefusal(props.card, "station-reprint", "Você não pode reimprimir este papel."),
);
const readyRefusal = computed(() => cardActionRefusal(props.card, "station-ready"));
const dismissRefusal = computed(() =>
  cardActionRefusal(props.card, "courier-reminder-dismiss"),
);
/** Ação de Alert com ganchos de teste ou nome acessível: o tipo `ButtonProps` não
 *  declara `data-*` nem `aria-label`, mas o Nuxt UI os repassa ao botão. */
function action(
  props: ButtonProps,
  attrs: Record<string, string>,
): ButtonProps {
  return { ...props, ...attrs };
}
// O selo único do cartão enxuto: o que muda o que o operador faz primeiro (a saída
// tocada, o prazo que decide sozinho, o bloqueio), senão a situação e o tempo.
const compactPill = computed<{ label: string; color: "error" | "warning" | "success" | "neutral" | "info" | "primary" }>(() => {
  if (handoff.value) return { label: handoff.value.label, color: "success" };
  const timeColor =
    clock.value.tone === "late"
      ? "error"
      : clock.value.tone === "warning"
        ? "warning"
        : clock.value.tone === "ready"
          ? "success"
          : "neutral";
  if (clock.value.countdown) return { label: clock.value.text, color: timeColor };
  if (seal.value.tone === "error" || seal.value.tone === "warning")
    return { label: seal.value.label, color: seal.value.tone };
  // Quem espera a hora da Cozinha não tem tempo a contar: o selo diz só a situação.
  if (!clock.value.text) return { label: props.card.status_label, color: "neutral" };
  const status =
    seal.value.label !== props.card.status_label &&
    !props.card.ready_at_iso &&
    !props.card.dispatched_at_iso
      ? `${props.card.status_label} · `
      : "";
  return { label: `${status}${clock.value.text}`, color: timeColor };
});
// O combinado (WP-G01): "Encomenda · Amanhã · A partir das 15h", a hora de hoje ou o
// que venceu. Nas duas formas do cartão: o enxuto é o do Painel de mesa, onde se aceita.
const promise = computed(() => schedulePromise(props.card));
// A hora da Cozinha (WP-G02): a encomenda do dia que ainda espera a hora dela diz
// quando chega. Sem relógio e sem gesto em primeiro plano até lá.
const wait = computed(() => kitchenWait(props.card));
// A terceira linha: o que saiu com o entregador (maquininha, troco) ou o andamento;
// sem nada disso, os itens.
const compactDetail = computed(() =>
  [onRoad.value, props.card.change_label, progressLines.value[0]?.text]
    .filter(Boolean)
    .join(" · "),
);

function nuxtIcon(icon: string): string {
  return icon.startsWith("lucide:")
    ? `i-lucide-${icon.slice("lucide:".length)}`
    : icon;
}
</script>

<template>
  <!-- O cartão enxuto do Painel (prévia `gestor-d`): o pedido que espera você ganha a
       moldura na cor principal (`data-highlight="true"` do tema); o "Próximo" da
       saída, o halo (`ready`). -->
  <NuxtCard
    v-if="compact"
    as="article"
    :class="expanded ? EXPANDED : undefined"
    :variant="selected ? 'subtle' : 'outline'"
    :data-card-state="handoff ? 'handoff' : seal.tone"
    :data-focus-target="orderFocusKey(card.ref)"
    :data-highlight="next ? 'ready' : card.attention && !handoff ? 'true' : undefined"
    :aria-selected="selecting ? selected : undefined"
    data-card-compact
    @pointerdown="pressStart"
    @pointerup="pressEnd"
    @pointerleave="pressEnd"
    @pointercancel="pressEnd"
  >
    <div class="flex flex-col gap-1">
    <!-- O código, o relógio e o valor decidem: nunca se cortam. O que não cabe na linha
         desce inteiro, e o relógio só quebra por dentro quando sozinho não cabe nela. -->
    <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1" :class="handoff ? 'opacity-55' : ''">
      <NuxtButton
        v-if="selecting"
        :icon="selected ? 'i-lucide-check-square-2' : 'i-lucide-square'"
        color="neutral"
        variant="ghost"
        square
        class="self-center"
        :aria-label="selected ? 'Desmarcar pedido' : 'Selecionar pedido'"
        :aria-pressed="selected"
        data-card-select
        @click="emit('toggle-select')"
      />
      <NuxtLink
        v-if="canOpen"
        :to="`/${card.ref}`"
        class="-my-3 inline-flex min-h-11 min-w-11 shrink-0 items-center text-xl font-bold leading-none text-highlighted hover:underline"
        :class="handoff ? 'line-through decoration-success/60' : ''"
        :aria-label="`Abrir pedido ${card.ref}`"
        >{{ code.code }}</NuxtLink
      >
      <span
        v-else
        class="shrink-0 text-xl font-bold leading-none text-highlighted"
        data-card-code
        >{{ code.code }}</span
      >
      <NuxtBadge
        class="min-w-0 self-center text-start"
        :color="compactPill.color"
        :role="clock.countdown ? 'timer' : undefined"
        data-card-clock
        >{{ compactPill.label }}</NuxtBadge
      >
      <span class="ms-auto shrink-0 tnum text-muted">{{ card.total_display }}</span>
    </div>
    <!-- Quem e como recebe. O corte cai no nome e no canal, nunca em "Retirada" ou
         "Entrega": é o que decide para onde o pedido vai (P2-04). Aberto, desce inteira. -->
    <div class="flex gap-2">
      <p
        class="flex min-w-0 flex-1 gap-1"
        :class="expanded ? 'flex-wrap' : ''"
        :title="`${who} · ${card.fulfillment_label}`"
        data-card-who
      >
        <span class="min-w-0 truncate">{{ who }}</span
        ><span class="shrink-0" data-card-fulfillment
          >· {{ card.fulfillment_label }}</span
        >
      </p>
      <OrderCardExpand v-model:open="expanded" />
    </div>
    <NuxtBadge
      v-if="promise && !handoff"
      class="max-w-full self-start"
      :color="promise.color"
      :icon="promise.icon"
      :data-card-promise="promise.state"
    >
      <!-- O texto quebra a linha, nunca corta: o dia e a hora são o motivo do selo. -->
      <span class="whitespace-normal text-start">{{ promise.label }}</span>
    </NuxtBadge>
    <NuxtBadge
      v-if="wait && !handoff"
      class="max-w-full self-start"
      color="neutral"
      :icon="wait.icon"
      data-card-kitchen-wait
    >
      <span class="whitespace-normal text-start">{{ wait.label }}</span>
    </NuxtBadge>
    <!-- fila de espera (#3177): o mesmo selo do cartão do celular. Pedido que espera
         o lote ou a vez do cliente não é pedido travado. -->
    <NuxtBadge
      v-if="card.waitlist_label && !handoff"
      class="max-w-full self-start"
      :color="card.waitlist_state === 'confirming' ? 'primary' : 'neutral'"
      icon="i-lucide-hourglass"
      :label="card.waitlist_label"
      data-waitlist-badge
    />
    <NuxtBadge
      v-if="payAlert && !handoff"
      class="max-w-full self-start"
      :color="payAlert.color"
      :icon="payAlert.icon"
      data-card-payment-alert
    >
      <span class="whitespace-normal text-start">{{ payAlert.label }}</span>
    </NuxtBadge>
    <p
      v-if="card.items_summary"
      class="truncate op-micro text-muted"
      :title="card.items_summary"
    >
      {{ card.items_summary }}
    </p>
    <p
      v-if="compactDetail && !handoff"
      class="truncate op-micro text-muted"
      :title="compactDetail"
      data-card-detail
    >
      {{ compactDetail }}
    </p>
    <!-- as exceções, só quando existem (sem botão no rodapé, moram na linha do ⋮) -->
    <OrderCardNotices v-if="!noticesBesideMenu" :notices="notices" />
    <!-- O "pronto sozinho" com Desfazer mora na faixa "O sistema fez", abaixo do
         cabeçalho do Painel; aqui não se repete. -->
    <div
      v-if="danfe && !danfe.attention && !handoff"
      class="flex items-center gap-1.5 op-micro text-muted"
      data-danfe
    >
      <span class="min-w-0 flex-1 truncate" data-danfe-status>{{ danfe.status }}</span>
      <NuxtButton
        icon="i-lucide-printer"
        :label="danfePrinting || danfe.sending ? 'Imprimindo…' : danfe.action"
        color="neutral"
        variant="ghost"
        class="shrink-0"
        :disabled="danfePrinting || danfe.sending"
        data-danfe-print
        @click="emit('print-danfe')"
      />
    </div>
    <!-- O2: os próprios botões do cartão (tentar de novo) -->
    <NuxtAlert
      v-if="error"
      color="error"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="error"
      :close="action({}, { 'aria-label': 'Dispensar aviso' })"
      data-card-error
      @update:open="emit('dismiss-error')"
    />
    <div class="mt-1.5">
      <OrderCardActions
        :card="card"
        :busy="busy"
        :handoff="handoff"
        :primary="primary"
        :secondary="secondary"
        :primary-label="primaryLabel"
        :waiting-for="waitingFor"
        :can-open="canOpen"
        :selecting="selecting"
        :selected="selected"
        @action="(ref_) => emit('action', ref_)"
        @toggle-assign="emit('toggle-assign')"
        @toggle-select="emit('toggle-select')"
        @select-mode="emit('select-mode')"
        @volumes="(count) => emit('volumes', count)"
        @station-recall="(pk) => emit('station-recall', pk)"
      >
        <template v-if="noticesBesideMenu" #lone>
          <OrderCardNotices :notices="notices" />
        </template>
      </OrderCardActions>
    </div>
    </div>
  </NuxtCard>
  <NuxtCard
    v-else
    as="article"
    class="grid grid-cols-[minmax(0,1fr)] grid-rows-[auto_1fr_auto]"
    :class="expanded ? EXPANDED : undefined"
    :variant="selected ? 'subtle' : 'outline'"
    :data-card-state="handoff ? 'handoff' : seal.tone"
    :data-focus-target="orderFocusKey(card.ref)"
    :data-highlight="next ? 'ready' : undefined"
    :aria-selected="selecting ? selected : undefined"
    @pointerdown="pressStart"
    @pointerup="pressEnd"
    @pointerleave="pressEnd"
    @pointercancel="pressEnd"
  >
    <template #header>
      <!-- Duas linhas (dono, 07/10/2026: cartão mais compacto): o código e os selos na
           primeira; quem e o canal na segunda, numa linha só. -->
      <div class="flex flex-col gap-1" :class="handoff ? 'opacity-55' : ''">
        <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
          <NuxtButton
            v-if="selecting"
            :icon="selected ? 'i-lucide-check-square-2' : 'i-lucide-square'"
            color="neutral"
            variant="ghost"
            square
            :aria-label="selected ? 'Desmarcar pedido' : 'Selecionar pedido'"
            :aria-pressed="selected"
            data-card-select
            @click="emit('toggle-select')"
          />
          <NuxtLink
            v-if="canOpen"
            :to="`/${card.ref}`"
            class="group -my-1.5 flex min-h-11 min-w-11 shrink-0 items-center"
            :aria-label="`Abrir pedido ${card.ref}`"
          >
            <span
              class="block op-code group-hover:underline"
              :class="handoff ? 'line-through decoration-success/60' : ''"
              >{{ code.code }}</span
            >
          </NuxtLink>
          <span
            v-else
            class="block shrink-0 op-code"
            :class="handoff ? 'line-through decoration-success/60' : ''"
            data-card-code
            >{{ code.code }}</span
          >
          <span
            v-if="card.channel_display_id"
            class="shrink-0 text-xs font-medium tnum text-muted-foreground"
            data-channel-display-id
            >iFood #{{ card.channel_display_id }}</span
          >
          <!-- Os selos dividem o que sobra da linha, um embaixo do outro se preciso; se
               nem o maior cabe inteiro ali, descem juntos. Nenhum se corta. -->
          <div
            v-if="!handoff"
            class="flex w-min flex-auto flex-wrap justify-end gap-1 whitespace-nowrap"
          >
            <NuxtBadge
              :color="
                seal.tone === 'error'
                  ? 'error'
                  : seal.tone === 'success'
                    ? 'success'
                    : seal.tone === 'warning'
                      ? 'warning'
                      : seal.tone === 'info'
                        ? 'info'
                        : seal.tone === 'primary'
                          ? 'primary'
                          : 'neutral'
              "
              data-card-seal
              >{{ seal.label }}</NuxtBadge
            >
            <NuxtBadge
              v-if="clock.countdown"
              :color="
                clock.tone === 'late'
                  ? 'error'
                  : clock.tone === 'warning'
                    ? 'warning'
                    : clock.tone === 'ready'
                      ? 'success'
                      : 'neutral'
              "
              :title="
                card.confirmation_action === 'cancel'
                  ? 'Cancelado automaticamente se vencer'
                  : 'Confirmado automaticamente se vencer'
              "
              role="timer"
              aria-live="off"
              data-card-clock
              >{{ clock.text }}</NuxtBadge
            >
            <NuxtBadge
              v-else-if="clock.text"
              :color="
                clock.tone === 'late'
                  ? 'error'
                  : clock.tone === 'warning'
                    ? 'warning'
                    : clock.tone === 'ready'
                      ? 'success'
                      : 'neutral'
              "
              data-card-clock
              >{{ seal.label !== card.status_label && !card.ready_at_iso && !card.dispatched_at_iso ? `${card.status_label} · ` : "" }}{{ clock.text }}</NuxtBadge
            >
          </div>
          <span v-else class="ms-auto shrink-0 op-micro text-muted-foreground"
            >{{ card.fulfillment_label
            }}<template v-if="pack"> · {{ pack }}</template></span
          >
        </div>
        <div class="flex gap-2">
          <p
            class="min-w-0 flex-1 truncate op-title"
            :title="who"
            data-card-who
          >
            <span>{{ card.customer_name || "Sem cliente" }}</span
            ><template v-if="card.channel_name"
              >{{ " "
              }}<span class="font-normal text-muted-foreground"
                >· {{ card.channel_name }}</span
              ></template
            >
          </p>
          <OrderCardExpand v-model:open="expanded" />
        </div>
      </div>
    </template>

    <div class="flex h-full flex-col gap-3">
      <!-- Entregue, na janela do desfazer: o cartão fica no lugar; o tempo mora no
           próprio Desfazer do rodapé (o fundo esvazia até a janela fechar). -->
      <template v-if="handoff">
        <NuxtBadge
          class="self-start"
          color="success"
          icon="i-lucide-check"
          :label="handoff.label"
          :data-undo="handoff.kind"
        />
        <p class="op-micro leading-snug text-muted-foreground" data-undo-detail>
          {{ handoff.detail
          }}<span v-if="handoff.alreadyOut" data-undo-already-out>
            · {{ handoff.alreadyOut }}</span
          >
        </p>
      </template>

      <template v-else>
        <!-- etiquetas cheias: os fatos do pedido, com ícone (um estilo só) -->
        <div class="flex flex-wrap gap-2" data-card-tags>
          <NuxtBadge
            color="neutral"
            :icon="
              card.fulfillment_type === 'delivery'
                ? 'i-lucide-bike'
                : 'i-lucide-store'
            "
            :label="card.fulfillment_label"
          />
          <!-- Volume é fato do pedido e, portanto, Badge. A edição permanece na ação
             "Volumes" do menu oficial do cartão; não se disfarça Button de etiqueta. -->
          <NuxtBadge
            v-if="pack"
            color="neutral"
            icon="i-lucide-package"
            :label="pack"
            :data-card-pack="card.volumes ? 'volumes' : 'items'"
          />
          <NuxtBadge
            v-if="checkBadge"
            :color="checkBadge.complete ? 'primary' : 'neutral'"
            :icon="checkBadge.complete ? 'i-lucide-package-check' : 'i-lucide-scan-barcode'"
            :label="checkBadge.label"
            :data-card-volume-check="checkBadge.complete ? 'complete' : 'partial'"
          />
          <NuxtBadge
            v-if="promise"
            :color="promise.color"
            :icon="promise.icon"
            :data-card-promise="promise.state"
          >
            <!-- O texto quebra a linha, nunca corta: o dia e a hora são o motivo do selo. -->
            <span class="whitespace-normal text-start">{{ promise.label }}</span>
          </NuxtBadge>
          <NuxtBadge
            v-if="wait"
            color="neutral"
            :icon="wait.icon"
            data-card-kitchen-wait
          >
            <span class="whitespace-normal text-start">{{ wait.label }}</span>
          </NuxtBadge>
          <!-- fila de espera: o pedido não está parado, está esperando o lote -->
          <NuxtBadge
            v-if="card.waitlist_label"
            :color="
              card.waitlist_state === 'confirming' ? 'primary' : 'neutral'
            "
            icon="i-lucide-hourglass"
            :label="card.waitlist_label"
            data-waitlist-badge
          />
          <NuxtBadge
            v-if="card.is_gift"
            color="neutral"
            icon="i-lucide-gift"
            role="img"
            :aria-label="
              card.gift_has_recipient
                ? 'Presente com destinatário'
                : 'Embalar para presente'
            "
            data-gift-badge
          />
          <NuxtBadge
            v-if="card.has_customer_note"
            color="neutral"
            icon="i-lucide-message-square"
            role="img"
            aria-label="Tem observação do cliente"
            data-customer-note-badge
          />
          <NuxtBadge
            v-if="card.assigned_operator"
            color="primary"
            icon="i-lucide-user-check"
            :label="card.assigned_operator"
            data-card-assigned
          />
        </div>

        <p class="op-body text-foreground/85" :title="card.items_summary">
          {{ card.items_summary }}
        </p>

        <p
          v-if="card.courier_status_label"
          class="flex items-center gap-1.5 truncate op-micro text-muted-foreground"
        >
          <Icon name="lucide:bike" class="size-3.5 shrink-0" />
          {{ card.courier_status_label }}
        </p>
        <!-- para onde vai -->
        <p
          v-if="card.delivery_address"
          class="flex items-center gap-1.5 op-micro text-muted-foreground"
          :title="card.delivery_address"
          data-card-address
        >
          <Icon name="lucide:map-pin" class="size-3.5 shrink-0" />
          <span class="truncate">{{ card.delivery_address }}</span>
        </p>
        <!-- troco da entrega: o que o cliente disse, o que saiu da gaveta, o que voltou -->
        <p
          v-if="card.change_label"
          class="flex items-center gap-1.5 op-micro text-muted-foreground"
          :class="{ 'font-medium text-foreground': card.change_back_pending }"
          data-change-label
        >
          <Icon name="lucide:coins" class="size-3.5 shrink-0" />
          <span class="truncate">{{ card.change_label }}</span>
        </p>
        <!-- a maquininha na rua: o único sinal dela no painel é esta linha -->
        <p
          v-if="onRoad"
          class="flex items-center gap-1.5 op-micro font-medium"
          data-equipment-label
        >
          <Icon
            :name="
              card.equipment_label ? 'lucide:smartphone-nfc' : 'lucide:bike'
            "
            class="size-3.5 shrink-0"
          />
          <span class="truncate">{{ onRoad }}</span>
        </p>

        <!-- andamento: uma frase por coisa que o pedido espera (a estação que pede
             alguém vira pílula de aviso, em notices) -->
        <ul
          v-if="progressLines.length && !handoff"
          class="flex flex-col gap-1"
          data-card-progress
        >
          <li
            v-for="line in progressLines"
            :key="line.key"
            class="flex items-center gap-1.5 op-label text-muted-foreground"
          >
            <Icon :name="line.icon" class="size-3.5 shrink-0" />
            <span class="min-w-0">{{ line.text }}</span>
          </li>
        </ul>

        <!-- a última estação fechou o pedido: "Pronto pela Cozinha · desfazer" -->
        <div
          v-if="undo && undo.kind === 'auto_ready'"
          class="flex flex-wrap items-center gap-2"
          :data-undo="undo.kind"
        >
          <NuxtBadge
            color="neutral"
            icon="i-lucide-sparkles"
            :label="undo.label"
          />
          <NuxtButton
            v-if="undo.canUndo"
            label="Desfazer"
            color="neutral"
            variant="ghost"
            :disabled="busy"
            data-undo-button
            @click="emit('action', undo.action)"
          />
          <span class="op-micro text-muted-foreground" data-undo-detail>{{
            undo.detail
          }}</span>
          <span
            v-if="undo.alreadyOut"
            class="op-micro text-muted-foreground"
            data-undo-already-out
            >· {{ undo.alreadyOut }}</span
          >
        </div>

        <!-- DANFE que saiu ou vai sair sozinha é fato, com a reimpressão compacta ao lado;
             a que não saiu é aviso (notices). -->
        <div
          v-if="danfe && !danfe.attention"
          class="flex items-center gap-1.5 op-micro text-muted-foreground"
          data-danfe
        >
          <Icon
            :name="
              card.danfe_printed ? 'lucide:receipt-text' : 'lucide:receipt'
            "
            class="size-3.5 shrink-0"
          />
          <span class="min-w-0 flex-1 truncate" data-danfe-status>{{
            danfe.status
          }}</span>
          <NuxtButton
            icon="i-lucide-printer"
            :label="
              danfePrinting || danfe.sending ? 'Imprimindo…' : danfe.action
            "
            color="neutral"
            variant="outline"
            class="shrink-0"
            :disabled="danfePrinting || danfe.sending"
            data-danfe-print
            @click="emit('print-danfe')"
          />
        </div>
      </template>

      <!-- avisos: a pílula com cor e nome; o texto e o gesto no Popover (sem botão no
           rodapé, moram na linha do ⋮) -->
      <OrderCardNotices v-if="!noticesBesideMenu" :notices="notices" />
      <p
        v-if="card.ifood_schedule_label"
        class="op-micro text-muted-foreground"
        data-ifood-schedule
      >
        {{ card.ifood_schedule_label }}
      </p>
      <!-- Com entregador do iFood quem conduz depois do aceite é o iFood: o card
           mostra onde está o entregador (dono, 12/11/2026). -->
      <NuxtBadge
        v-if="card.ifood_logistics_label"
        class="self-start"
        color="info"
        icon="i-lucide-bike"
        :label="card.ifood_logistics_label"
        data-ifood-logistics
      />
      <NuxtBadge
        v-if="card.ifood_pickup_code_label"
        class="self-start"
        color="neutral"
        icon="i-lucide-key-round"
        :label="card.ifood_pickup_code_label"
        data-ifood-pickup-code
      />

      <!-- erro da ação: a razão do servidor, à vista até dispensar -->
      <!-- O2: os próprios botões do cartão (tentar de novo) -->
      <NuxtAlert
        v-if="error"
        color="error"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="error"
        :close="action({}, { 'aria-label': 'Dispensar aviso' })"
        data-card-error
        @update:open="emit('dismiss-error')"
      />

      <div class="flex-1" />

      <!-- pagamento e total, logo acima do gesto -->
      <div v-if="!handoff" class="flex items-baseline justify-between gap-2">
        <NuxtBadge
          v-if="payment"
          class="min-w-0"
          :color="paymentColor"
          :icon="paymentIcon.replace('lucide:', 'i-lucide-')"
          data-card-payment
        >
          <!-- A frase quebra a linha, nunca corta: "Pagamento simulado, sem dinheiro"
               é o motivo do selo. -->
          <span class="whitespace-normal text-start">{{ payment }}</span>
        </NuxtBadge>
        <span class="shrink-0 op-title tnum">{{ card.total_display }}</span>
      </div>
    </div>

    <!-- O próximo gesto ocupa o footer oficial do Card, como na receita do
         Kitchen Sink. A divisão e o padding passam a pertencer ao NuxtCard. -->
    <template #footer>
      <!-- @container: o rodapé decide pela própria largura (card largo, coluna estreita,
           grade da Saída), não pelo breakpoint da página. -->
      <OrderCardActions
        :card="card"
        :busy="busy"
        :handoff="handoff"
        :primary="primary"
        :secondary="secondary"
        :primary-label="primaryLabel"
        :waiting-for="waitingFor"
        :can-open="canOpen"
        :selecting="selecting"
        :selected="selected"
        @action="(ref_) => emit('action', ref_)"
        @toggle-assign="emit('toggle-assign')"
        @toggle-select="emit('toggle-select')"
        @select-mode="emit('select-mode')"
        @volumes="(count) => emit('volumes', count)"
        @station-recall="(pk) => emit('station-recall', pk)"
      >
        <template v-if="noticesBesideMenu" #lone>
          <OrderCardNotices :notices="notices" />
        </template>
      </OrderCardActions>
    </template>
  </NuxtCard>
</template>
