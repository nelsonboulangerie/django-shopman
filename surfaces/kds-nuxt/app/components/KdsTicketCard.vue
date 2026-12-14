<script setup lang="ts">
// Ticket de preparo, no desenho da prévia v4 (`cozinha-estacao4.html`, `.tk`). TRÊS
// zonas, na ordem em que a cozinha pergunta (QUE PEDIDO · QUANTO TEMPO · QUE TAREFA)
// e um só ato por vez:
//
// - IDENTIDADE (topo): o código grande e, embaixo, "Retirada"/"Entrega" (prévia v4,
//   nota 6: sem canal, telefone nem cliente; só a encomenda diz o cliente, com quem a
//   hora foi combinada); "iniciado por Rafael às 21:56 · retira às 22:30" logo abaixo
//   quando houver (nota 7); à direita o relógio (o tempo contra a meta num número só, a cor diz se
//   está no prazo; com hora combinada, "para 17h", P2-16) e a pílula do estado ("Atrasado", "Novo", "Em preparo",
//   "Bloqueado").
// - TAREFA (meio): os itens, inteiros. Nome e observação quebram linha, e o card
//   cresce o quanto precisar; ticket longo deixa a linha da grade mais alta em vez de
//   cortar a lista (a ordem da fila não muda por isso, `focusSlice`).
// - AÇÃO (base): UM botão, com o ato escrito: "Iniciar preparo" → "Pronto W07"
//   (o mesmo nome no polegar do celular, `thumbActionLabel`). Quando o servidor
//   recusaria o Pronto (pagamento não confirmado), o
//   card diz ANTES do toque, numa caixa com cadeado, e o botão fica tracejado.
//
// A área grande (identidade + itens) faz o que é SEGURO: abre o detalhe. O ato que
// sai da cozinha exige o botão rotulado.
//
// Pronto não some com o card: por 5 s ele fica no lugar, apagado, com
// "Desfazer" exatamente onde o dedo acabou de tocar. O tempo mora no próprio botão
// (`OperatorTimedButton` do kit: o fundo esvazia até a janela fechar), e o botão é o
// MESMO do Pronto (verde sólido, mesmo tamanho): muda só o texto (dono, 09/10/2026).
// No celular o Pronto foi tocado na ação na base, e é LÁ que o Desfazer fica, no
// mesmo botão (`action.timed` da `OperatorActionBar`); o card só apaga.
//
// O preparo é estado do TICKET, guardado no servidor: todos os tablets veem quem
// já pegou o pedido.
//
// MUDANÇA (dono, 10/10/2026: "com alarde, a cada mudança. Jamais silenciosamente!"):
// o pedido que mudou depois de chegar à cozinha fica com moldura vermelha, a pílula
// "Mudou" e uma caixa com o que mudou, uma linha por mudança, logo abaixo do código; o
// botão da base vira a ciência ("Recebi o cancelamento" ou "Visto"), vermelho sólido, e
// só depois dele o card volta a ser trabalho. O pedido que caiu inteiro chega como card
// "Cancelado": os itens riscados, "Não preparar." e a mesma ciência.
import type { KDSTicketProjection } from "~/types/kds";
import {
  cancelledHeadline,
  cardScale,
  changeIcon,
  KDS_ARM_DELAY_MS,
  KDS_UNDO_WINDOW_MS,
  pillClass,
  splitRef,
  cardActionLabel,
  thumbActionLabel,
  ticketAction,
  ticketClockLabel,
  ticketOverline,
  ticketPill,
  ticketStartLine,
  ticketTone,
  needsAcknowledgement,
  toneNextSurface,
  toneTimerChip,
  type KDSDensity,
} from "~/presentation/board";
import KdsCardButton, { type KdsCardButtonTone } from "~/components/KdsCardButton.vue";
import KdsTestOrderBanner from "~/components/KdsTestOrderBanner.vue";

const props = withDefaults(
  defineProps<{
    ticket: KDSTicketProjection;
    density?: KDSDensity;
    next?: boolean;
    /** Ticket adicional de um pedido que já passou por esta estação. */
    addition?: boolean;
    /** Marcado Pronto com a janela de "Desfazer" ainda aberta. */
    finishing?: boolean;
    /** Fim da janela do "Desfazer" (epoch ms), guardado pelo quadro: o card pode
     *  montar de novo sem reiniciar a janela. Sem ele, conta do momento em que abriu. */
    finishUntil?: number;
    /** Rótulo fino acima do código (celular: "Agora"). */
    eyebrow?: string;
    /** Celular: o ato do ticket em foco mora na ação na base (`OperatorActionBar`, na
     *  página), o Desfazer inclusive, no mesmo botão do Pronto. O card não tem botão. */
    actionInBar?: boolean;
    /** Mesa: a célula da grade em que o card está ("linha.coluna"). Quando ela muda, o
     *  card foi parar em outro lugar da tela e o Pronto volta a esperar. */
    cell?: string;
  }>(),
  {
    density: "cozy",
    next: false,
    addition: false,
    finishing: false,
    finishUntil: undefined,
    eyebrow: "",
    actionInBar: false,
    cell: "",
  },
);
const emit = defineEmits<{ start: []; finish: []; seen: []; locked: []; undo: []; open: []; hold: [] }>();

const tone = computed(() => ticketTone(props.ticket.timer_class, props.ticket.status));
const code = computed(() => splitRef(props.ticket.order_ref).code);
const overline = computed(() => ticketOverline(props.ticket));
const startLine = computed(() => ticketStartLine(props.ticket));
const finishLocked = computed(() => Boolean(props.ticket.finish_block_label) && !props.finishing);
// Pede ciência agora: mudou depois de chegar, ou caiu inteiro.
const alarm = computed(() => needsAcknowledgement(props.ticket) && !props.finishing);
const cancelled = computed(() => props.ticket.is_cancelled || props.ticket.status === "cancelled");
// O aviso "Era a comanda Mesa 5" já diz o nome antigo: o riscado do subtítulo sai,
// para o nome não aparecer duas vezes no mesmo card.
const announcesRename = computed(() => (props.ticket.changes ?? []).some((change) => change.kind === "moved"));
// Toque longo (celular, prévia v4 nota 7): desfazer, reabrir e ver o pedido, sem botões
// a mais na tela. A página decide se escuta (`@hold`).
const longPress = useLongPress(() => emit("hold"));

// Armar o Pronto: o botão fica no MESMO lugar nos dois estados, então o toque
// que INICIOU não pode, quicando, marcar Pronto também. O rótulo já é "Pronto"
// durante o intervalo — o que muda é só ele não aceitar o toque. Card que
// já chega em preparo (outro tablet, recarga) nasce armado.
const armed = ref(props.ticket.status !== "pending");
let armTimer: ReturnType<typeof setTimeout> | null = null;
function holdArm() {
  armed.value = false;
  if (armTimer) clearTimeout(armTimer);
  armTimer = setTimeout(() => (armed.value = true), KDS_ARM_DELAY_MS);
}
watch(
  () => props.ticket.status,
  (status, previous) => {
    if (status === "in_progress" && previous === "pending") {
      holdArm();
    } else if (status !== "in_progress") {
      if (armTimer) clearTimeout(armTimer);
      armed.value = status !== "pending";
    }
  },
);
// Na mesa a grade se reorganiza (um Pronto sai, um pedido urgente entra) e o card em
// preparo assume a célula onde o dedo já vinha: o Pronto dele espera de novo, como a
// base do celular faz quando o pedido em foco troca (`barNeedsArmDelay`). Cada troca
// recomeça a espera. O card que nasce na célula não espera: só quem mudou de lugar.
watch(
  () => props.cell,
  (cell, previous) => {
    if (cell && previous && cell !== previous && props.ticket.status === "in_progress") holdArm();
  },
);
onBeforeUnmount(() => {
  if (armTimer) clearTimeout(armTimer);
});

const action = computed(() =>
  ticketAction(props.ticket, {
    armed: armed.value,
    finishing: props.finishing,
  }),
);

function onAction() {
  if (!action.value.enabled) return;
  const kind = action.value.kind;
  if (kind === "start") emit("start");
  else if (kind === "finish") emit("finish");
  else if (kind === "seen") emit("seen");
  else if (kind === "locked") emit("locked");
  else if (kind === "undo") emit("undo");
}

// Nome acessível do botão: o rótulo já diz o ato; o leitor de tela precisa saber
// de QUE pedido é o ato, porque na grade há muitos botões com o mesmo texto.
const actionAria = computed(() => {
  const kind = action.value.kind;
  if (kind === "start") return `Iniciar o preparo do pedido ${code.value}`;
  if (kind === "finish") return `Marcar o pedido ${code.value} como pronto`;
  if (kind === "undo") return `Desfazer o Pronto do pedido ${code.value}`;
  if (kind === "seen") return `${action.value.label}: pedido ${code.value}`;
  if (kind === "locked")
    return `Pedido ${code.value}: ${props.ticket.finish_block_label}. ${props.ticket.finish_block_reason}`;
  return "";
});

// Tom do botão por ato (v4): o convite do PRÓXIMO é o único sólido de iniciar; os
// outros convites são contornados; Pronto é verde sólido; travado é tracejado.
const actionTone = computed<KdsCardButtonTone>(() => {
  const kind = action.value.kind;
  if (kind === "start") return props.next ? "lead" : "invite";
  if (kind === "finish") return "confirm";
  if (kind === "seen") return "alarm";
  if (kind === "locked") return "locked";
  return "outline";
});

const pill = computed(() =>
  props.finishing
    ? null
    : ticketPill(props.ticket, { next: props.next, blocked: finishLocked.value }),
);
const surface = computed(() => {
  if (props.finishing) return "border border-dashed border-border bg-muted/40";
  // A moldura do alarme é a do "próximo atrasado" (borda de 2 px e halo), em vermelho:
  // é o card mais alto da tela até alguém dar ciência.
  if (alarm.value) return toneNextSurface("late");
  if (props.next) return toneNextSurface(tone.value);
  if (finishLocked.value) return "border border-destructive/50 bg-card";
  if (props.ticket.status === "in_progress") return "border border-primary/50 bg-card";
  return "border border-border bg-card";
});
const timerChip = computed(() => toneTimerChip(tone.value));
// O Pronto leva o código em todo tamanho ("Pronto W07"); no celular o Desfazer também
// leva ("Desfazer W07"), porque o ato do momento está na base, longe do card.
const actionLabel = computed(() =>
  props.actionInBar ? thumbActionLabel(action.value, code.value) : cardActionLabel(action.value, code.value),
);
// O prazo do Desfazer: o do quadro, ou, sem ele, o instante em que o card o viu abrir.
const undoUntil = ref(0);
watch(
  () => [props.finishing, props.finishUntil] as const,
  ([finishing, until]) => {
    undoUntil.value = finishing ? (until ?? (undoUntil.value || Date.now() + KDS_UNDO_WINDOW_MS)) : 0;
  },
  { immediate: true },
);
// Moldura comum (margem, ritmo, código, botão) + o que só o preparo tem: o relógio e
// o corpo dos itens e das notas. `timerH` segue a escada do canon do kit
// (operator-base.css, "ALTURAS DE CONTROLE"): h-9 = chip, h-11 = controle.
// `itemNote` é a observação do item: um passo abaixo do item, nunca dois. Ela é a
// ressalva que o cozinheiro lê a dois metros no rush ("Croque monsieur" / "sem glúten").
const d = computed(() => ({
  ...cardScale(props.density),
  ...{
    compact: { timer: "text-base", timerH: "h-9", item: "text-base leading-snug", itemNote: "text-sm", note: "text-xs" },
    cozy: { timer: "text-lg", timerH: "h-9", item: "text-lg leading-[1.375rem]", itemNote: "text-base", note: "text-sm" },
    roomy: { timer: "text-xl", timerH: "h-11", item: "text-xl leading-snug", itemNote: "text-lg", note: "text-base" },
  }[props.density],
}));
</script>

<template>
  <article
    class="relative flex w-full flex-col overflow-hidden rounded-xl transition"
    :class="[d.gap, d.padB, surface]"
    :data-status="ticket.status"
    :data-next="next || undefined"
  >
    <!-- ÁREA DE LEITURA: identidade + itens. Um toque aqui abre o detalhe — o gesto
         seguro fica com a área grande, o gesto que sai da cozinha fica no botão.
         O botão sem texto fica POR BAIXO da leitura de propósito (camada empilhada,
         `data-operator-overlap-allowed`): o texto por cima não tem toque e cai nele. -->
    <div class="relative flex flex-1 flex-col" v-bind="longPress" data-kds-hold>
      <NuxtButton
        v-if="!finishing && !cancelled"
        color="neutral"
        variant="ghost"
        class="absolute inset-0 z-0 rounded-b-none"
        :aria-label="`Ver o detalhe do pedido ${code}`"
        data-kds-open
        data-operator-overlap-allowed
        @click="emit('open')"
      />

      <div
        class="pointer-events-none relative z-10 flex flex-1 flex-col"
        :class="[d.inset, d.padT, d.gap, finishing ? 'opacity-45' : '']"
      >
        <!-- Pedido de teste da homologação do iFood: o aviso vem ANTES do código. -->
        <KdsTestOrderBanner
          v-if="ticket.test_order_label"
          :label="ticket.test_order_label"
          forbids="não produzir"
        />

        <!-- IDENTIDADE: código · Retirada/Entrega e cliente | relógio + pílula. -->
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0 flex-1">
            <!-- O que pede ciência diz isso no lugar da posição na fila (Agora, Próximo):
                 o código fica na mesma altura dos vizinhos da linha. -->
            <span
              v-if="alarm"
              class="block op-micro font-semibold text-error"
              data-kds-alarm-eyebrow
              >{{ cancelled ? "Cancelado" : "Mudou" }}</span
            >
            <span v-else-if="eyebrow" class="block op-micro text-muted-foreground">{{ eyebrow }}</span>
            <p
              class="whitespace-nowrap font-bold leading-none tracking-tight tabular-nums"
              :class="d.code"
            >
              {{ code }}
            </p>
            <!-- Na escala do card (`d.note`, a das notas e da caixa do que mudou): o 13 px
                 fixo do `op-label` ficava menor que tudo no card padrão e não crescia na
                 densidade Ampla (#2608, item 5). -->
            <div
              class="mt-1 flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1 font-medium text-muted-foreground"
              :class="d.note"
              data-kds-overline-row
            >
              <span
                v-if="addition"
                class="inline-flex h-6 items-center gap-1 rounded-full px-2 text-xs font-semibold pill-info"
              >
                <Icon name="lucide:plus" class="size-3" />Adicional
              </span>
              <span class="min-w-0 break-words" data-kds-overline>{{ overline }}</span>
              <span
                v-if="ticket.previous_tab_ref && !announcesRename"
                class="line-through"
                :title="`Comanda ${ticket.previous_tab_ref} já liberada`"
                >Comanda {{ ticket.previous_tab_ref }}</span
              >
            </div>
          </div>

          <!-- À direita, o relógio (o único chip com moldura) e a pílula do estado. -->
          <div class="flex shrink-0 flex-col items-end gap-1">
            <span
              v-if="!cancelled"
              class="inline-flex items-center gap-1.5 rounded-lg px-2.5 font-bold tabular-nums"
              :class="[timerChip, d.timerH, d.timer]"
            >
              <Icon
                :name="ticket.due_clock_display ? 'lucide:calendar-clock' : 'lucide:timer'"
                class="size-5 shrink-0"
                :class="tone === 'neutral' ? 'text-muted-foreground' : ''"
              />
              <span data-kds-clock>{{ ticketClockLabel(ticket) }}</span>
            </span>
            <span
              v-if="pill"
              class="inline-flex h-6 items-center gap-1.5 rounded-full px-2 text-xs font-semibold whitespace-nowrap"
              :class="pillClass(pill.tone)"
              data-kds-pill
            >
              <span class="size-1.5 rounded-full bg-current" aria-hidden="true" />{{ pill.label }}
            </span>
          </div>
        </div>

        <!-- Quem iniciou e a hora combinada (v4: "iniciado por Rafael às 21:56 · retira às 22:30"). -->
        <!-- A linha tem o lugar reservado mesmo vazia: ao iniciar, "iniciado por" não
             empurra o botão para baixo no meio do toque (beta 05/11, KDS-15). -->
        <p
          v-if="!cancelled"
          class="flex min-h-[1lh] min-w-0 items-start gap-1.5 op-micro text-muted-foreground"
          :class="startLine ? '' : 'invisible'"
          :aria-hidden="startLine ? undefined : 'true'"
          data-kds-started
        >
          <!-- Quem iniciou: a pessoa; sem ninguém, a hora combinada (a agenda) ou há
               quanto o pedido espera (o relógio). -->
          <template v-if="startLine">
            <Icon
              :name="ticket.started_by ? 'lucide:user-round' : ticket.due_time_display ? 'lucide:calendar-clock' : 'lucide:clock'"
              class="mt-px size-3.5 shrink-0"
              aria-hidden="true"
            />
            <span class="min-w-0 break-words">{{ startLine }}</span>
          </template>
        </p>

        <!-- MUDANÇA: o que mudou depois de chegar à cozinha, uma linha por mudança, até
             a ciência. Caixa sem borda dentro do card (D1), na cor do alarme. -->
        <div
          v-if="alarm"
          class="flex flex-col gap-1 rounded-md bg-error/12 px-2.5 py-2 font-semibold leading-snug text-error"
          :class="d.note"
          role="status"
          data-kds-changes
        >
          <p v-if="cancelled" class="flex items-start gap-1.5" data-kds-change="cancelled">
            <Icon name="lucide:ban" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span class="min-w-0 break-words">{{ cancelledHeadline(ticket) }}</span>
          </p>
          <template v-else>
            <p
              v-for="(change, idx) in ticket.changes"
              :key="idx"
              class="flex items-start gap-1.5"
              :data-kds-change="change.kind"
            >
              <Icon :name="changeIcon(change.kind)" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span class="min-w-0 whitespace-pre-wrap break-words">{{ change.text }}</span>
            </p>
          </template>
        </div>

        <!-- TAREFA: só os itens, inteiros. No cancelado inteiro, riscados. -->
        <ul
          class="flex flex-col divide-y divide-border border-t border-border"
          :class="cancelled ? 'text-muted-foreground line-through decoration-error decoration-2' : ''"
        >
          <li
            v-for="(item, idx) in ticket.items"
            :key="idx"
            class="flex items-start gap-2.5 py-1.5"
          >
            <span
              class="w-[2.5ch] shrink-0 font-semibold tabular-nums"
              :class="d.item"
              >{{ item.qty }}×</span
            >
            <div class="min-w-0 flex-1">
              <p class="break-words font-semibold" :class="d.item">{{ item.name }}</p>
              <!-- Toda observação do item ganha a caixa âmbar, curta ou longa: o
                   comprimento não decide o destaque (dono, DEV-2026-032). -->
              <p
                v-if="item.notes"
                class="mt-1 flex w-fit max-w-full items-start gap-1.5 rounded-md bg-warning/15 px-2.5 py-1 font-bold leading-snug text-warning"
                :class="d.itemNote"
                data-kds-item-note
              >
                <Icon name="lucide:message-square-warning" class="mt-0.5 size-4 shrink-0" />
                <span class="min-w-0 whitespace-pre-wrap break-words">Obs.: {{ item.notes }}</span>
              </p>
              <p
                v-if="item.stock_warning"
                class="mt-1 flex items-start gap-1.5 font-semibold leading-snug text-warning"
                :class="d.note"
              >
                <Icon name="lucide:triangle-alert" class="mt-0.5 size-4 shrink-0" />
                <span class="min-w-0 break-words">{{ item.stock_warning }}</span>
              </p>
            </div>
          </li>
        </ul>

        <!-- Notas do pedido: completas (podem ser alergia), destacadas, depois dos itens (v4). -->
        <div
          v-if="ticket.kitchen_note || ticket.customer_note"
          class="flex flex-col gap-1 rounded-md bg-warning/15 px-2.5 py-1.5 font-semibold leading-snug text-warning"
          :class="d.note"
          data-kds-order-notes
        >
          <p v-if="ticket.kitchen_note" class="flex items-start gap-1.5">
            <Icon name="lucide:chef-hat" class="mt-0.5 size-4 shrink-0" />
            <span class="min-w-0 whitespace-pre-wrap break-words">{{ ticket.kitchen_note }}</span>
          </p>
          <p v-if="ticket.customer_note" class="flex items-start gap-1.5">
            <Icon name="lucide:message-square-warning" class="mt-0.5 size-4 shrink-0" />
            <span class="min-w-0 whitespace-pre-wrap break-words">{{ ticket.customer_note }}</span>
          </p>
        </div>

        <!-- O motivo do bloqueio ANTES do toque (era um toast 5 s depois, K11). -->
        <div
          v-if="finishLocked"
          class="flex items-start gap-2 rounded-md border border-destructive/30 bg-destructive/12 px-2.5 py-1.5"
          data-kds-finish-block
        >
          <Icon name="lucide:lock" class="mt-0.5 size-4 shrink-0 text-destructive" />
          <p class="font-medium leading-snug" :class="d.note" data-kds-finish-block-text>
            <b class="text-destructive">{{ ticket.finish_block_label }}.</b>
            {{ ticket.finish_block_reason }}
          </p>
        </div>
      </div>
    </div>

    <!-- AÇÃO: um botão, o ato escrito nele, na base do card, dentro da moldura. No
         celular o ato do card em foco (e o Desfazer dele) está na ação na base da
         página. -->
    <div v-if="finishing && !actionInBar" :class="d.inset" data-kds-undo>
        <!-- O Desfazer é o MESMO botão do Pronto tocado (dono, 09/10/2026): o verde
             sólido, no mesmo tamanho e lugar; muda só o texto, e o fundo esvazia. -->
        <KdsCardButton
          tone="confirm"
          icon="lucide:undo-2"
          :label="actionLabel"
          :size-class="d.action"
          :timed="{ until: undoUntil, duration: KDS_UNDO_WINDOW_MS }"
          :aria-label="actionAria"
          data-kds-action
          @click="onAction"
        />
    </div>
    <div v-else-if="!actionInBar" :class="d.inset">
        <KdsCardButton
          :tone="actionTone"
          :icon="action.icon"
          :label="actionLabel"
          :size-class="d.action"
          :disabled="!action.enabled"
          :aria-label="actionAria"
          :title="action.kind === 'locked' ? ticket.finish_block_reason : undefined"
          data-kds-action
          @click="onAction"
        />
    </div>
  </article>
</template>
