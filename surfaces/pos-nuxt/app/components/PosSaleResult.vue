<script setup lang="ts">
// Tela de RESULTADO pós-venda (padrão Odoo/Shopify): tela cheia no fluxo de
// venda, no lugar do banner de antes. O troco é o herói (tipografia display),
// a prova digital (QR Pix / link do cartão) tem palco, e o CTA dominante é
// "Nova venda". Comportamento por método:
//   - dinheiro COM troco → a tela NUNCA some sozinha (confirmação explícita);
//   - pagamento exato/cartão/Pix confirmado → auto-avanço curto com contagem
//     visível e cancelável (qualquer toque cancela; reduced-motion desliga);
//   - Pix aguardando → sair exige toque explícito (o composable transforma a
//     prova pendente num chip no header, com o polling seguindo).
import {
  autoAdvanceSeconds,
  changeDisplay as toChangeDisplay,
  courierChangeLine,
  danfeOffer,
  danfePaperLine,
  enterAdvances,
  nextActionLabel,
  orderReadback,
  orderTicketLabel,
  paymentFailed,
  pixAwaiting,
  pixUnpaid,
  receiptPaperLine,
  type DanfePaperState,
  type DanfePaperTone,
  type PixPollStatus,
  type PosSaleResultSnapshot,
  type ReceiptPaperState,
  saleResultTitle,
  saleResultTone,
} from "~/presentation/saleResult";

const props = defineProps<{
  result: PosSaleResultSnapshot;
  pixStatus: PixPollStatus;
  canCancel: boolean;
  /** A nota aberta na tela ("" = sem acesso; a bobina independe disto). */
  danfeScreenUrl: string;
  printingReceipt: boolean;
  printingDanfe: boolean;
  /** Onde está a DANFE que a venda pediu (impressão automática ou o botão). */
  danfePaper?: DanfePaperState | null;
  /** Onde está a Via Recibo que a pessoa pediu na bobina (#5638). */
  receiptPaper?: ReceiptPaperState | null;
  /** Reenvio do link de pagamento em voo (só o pedido de link usa). */
  resendingLink?: boolean;
  /** A ficha do pedido (encomenda) está saindo na bobina. */
  printingTicket?: boolean;
}>();

const emit = defineEmits<{
  /** "Nova venda" (F2 também): a grade da próxima comanda livre. */
  newSale: [];
  /** Volta ao quadro de comandas: "Voltar às comandas" da encomenda e o fim da
   *  contagem, que não é toque de ninguém e por isso não abre comanda. */
  toTabs: [];
  /** ENCOMENDA: abre a próxima encomenda, como a "Nova encomenda" da seção. */
  newOrder: [];
  printReceipt: [];
  printDanfe: [];
  /** ENCOMENDA: a ficha do pedido para o painel de parede. */
  printTicket: [];
  cancelSale: [];
  paymentNotice: ["send" | "resend"];
}>();

const readback = computed(() => orderReadback(props.result));
// SEM CONEXÃO: a venda está guardada no dispositivo, não no servidor. Não há
// pedido para cancelar nem nota para imprimir ainda; a tela diz isso, e a lista
// das vendas guardadas (aviso do cabeçalho) acompanha o envio.
const offline = computed(() => Boolean(props.result.offline));
const title = computed(() => props.result.salesMode === "order"
  ? paymentFailed(props.result.payment) ? "Encomenda registrada, cobrança não criada" : "Encomenda registrada"
  : saleResultTitle(props.result.receipt.customerName, props.result.payment, props.pixStatus));
const chargeFailed = computed(() => paymentFailed(props.result.payment));
// O selo tem TRÊS estados, e só um deles é verde (ver `saleResultTone`).
const tone = computed(() => saleResultTone(props.result.payment, props.pixStatus));
const changeDisplay = computed(() => toChangeDisplay(props.result.changeQ));
// COBRANÇA NA ENTREGA/RETIRADA: o troco ainda não saiu da gaveta — é o que o
// entregador vai separar. Linha discreta, sem herói e sem segurar a tela.
const courierChange = computed(() => courierChangeLine(props.result.courierChangeQ));
// A DANFE por EXISTÊNCIA da nota, não por previsão (ver `danfeOffer`).
const danfe = computed(() => danfeOffer(props.result.fiscalState));
// O papel pedido nunca some calado: enviado, ou não confirmado e não saiu com o gesto.
// Um lugar só para cada via: a linha dela, aqui na tela do pedido (#5638).
type PaperLine = { kind: "receipt" | "danfe"; line: { text: string; tone: DanfePaperTone }; busy: boolean; reprint: () => void };
const paperLines = computed(() =>
  [
    { kind: "receipt", line: receiptPaperLine(props.receiptPaper ?? null), busy: props.printingReceipt, reprint: () => emit("printReceipt") },
    { kind: "danfe", line: danfePaperLine(props.danfePaper ?? null), busy: props.printingDanfe, reprint: () => emit("printDanfe") },
  ].filter((paper): paper is PaperLine => paper.line !== null),
);
const pixPending = computed(() => pixAwaiting(props.result.payment, props.pixStatus));
// O Pix VENCEU sem pagar. A venda está fechada, então o PDV não gera outro Pix:
// quem resolve é o pedido no Gestor, e o aviso leva até ELE (nunca um caminho
// escrito). Um aviso só na tela: o cartão do Pix só diz que o QR não vale mais.
const pixExpired = computed(() => !offline.value && pixUnpaid(props.result.payment, props.pixStatus));
const { attrsFor } = useOperatorAppLink();
const isOrder = computed(() => props.result.salesMode === "order");
const ctaLabel = computed(() => nextActionLabel(props.result.salesMode, pixPending.value));
const enterHint = computed(() => enterAdvances({
  changeQ: props.result.changeQ,
  payment: props.result.payment,
  pixStatus: props.pixStatus,
  salesMode: props.result.salesMode,
}));

// Auto-avanço: decidido UMA vez, na entrada da tela (presentation pura decide;
// aqui só corre o relógio). Qualquer toque na tela cancela a contagem — mexer
// nos verbos secundários é "quero ficar"; o CTA avança de todo jeito.
const countdown = ref(0);
let countdownTimer: number | null = null;
function cancelCountdown() {
  if (countdownTimer) {
    window.clearInterval(countdownTimer);
    countdownTimer = null;
  }
  countdown.value = 0;
}
onMounted(() => {
  // A encomenda precisa ficar disponível para conferir e imprimir a ficha do pedido.
  if (props.result.salesMode === "order") return;
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
  const seconds = autoAdvanceSeconds({
    changeQ: props.result.changeQ,
    payment: props.result.payment,
    pixStatus: props.pixStatus,
    reducedMotion,
  });
  if (!seconds) return;
  countdown.value = seconds;
  countdownTimer = window.setInterval(() => {
    countdown.value -= 1;
    if (countdown.value <= 0) {
      cancelCountdown();
      emit("toTabs");
    }
  }, 1000);
});
onBeforeUnmount(() => cancelCountdown());

function onToTabs() {
  cancelCountdown();
  emit("toTabs");
}

function onPrimary() {
  cancelCountdown();
  if (isOrder.value) emit("newOrder");
  else emit("newSale");
}
</script>

<template>
  <section
    class="flex h-full min-h-0 flex-col items-center justify-center gap-6 overflow-y-auto px-4 py-6 text-center"
    data-sale-result
    @pointerdown.capture="cancelCountdown"
  >
    <!-- Confirmação + identidade do pedido. ⚠️ O selo verde é uma AFIRMAÇÃO
         sobre o dinheiro: só aparece quando a cobrança ENTROU. Com o gateway
         recusando, o mesmo check dizia "concluída" numa venda que ninguém
         cobrou; com o Pix pendente, dizia o mesmo sobre dinheiro que ainda não
         tinha chegado. Agora são três estados, e dois deles não são verdes. -->
    <div class="grid justify-items-center gap-2">
      <div
        class="grid size-12 place-items-center rounded-full border"
        :class="tone === 'failed'
          ? 'border-destructive/40 bg-destructive/10 text-destructive'
          : tone === 'awaiting'
            ? 'border-info/40 bg-info/10 text-info'
            : 'border-success/40 bg-success/10 text-success'"
      >
        <Icon
          :name="tone === 'failed' ? 'lucide:alert-triangle' : tone === 'awaiting' ? 'lucide:clock' : 'lucide:check'"
          class="size-6"
          :class="tone === 'awaiting' ? 'motion-safe:animate-pulse' : ''"
        />
      </div>
      <h2 class="text-3xl font-semibold tracking-tight">{{ title }}</h2>
      <p class="text-sm text-muted-foreground">
        <template v-if="offline">{{ result.orderRef }}</template>
        <template v-else>Pedido <span class="font-mono">{{ result.orderRef }}</span></template>
        <template v-if="result.receipt.tabDisplay"> · Comanda {{ result.receipt.tabDisplay }}</template>
        · {{ result.receipt.totalDisplay }}
      </p>
    </div>

    <!-- VENDA GUARDADA SEM CONEXÃO: o que ela é e o que vai acontecer com ela. -->
    <div
      v-if="offline"
      class="grid w-full max-w-md gap-1 rounded-md border p-4 text-left"
      :class="result.offline?.sentOrderRef ? 'border-border bg-card' : 'border-warning/40 bg-warning/5'"
      role="status"
      data-sale-result-offline
    >
      <template v-if="result.offline?.sentOrderRef">
        <p class="flex items-center gap-2 text-sm font-semibold" data-sale-result-offline-sent>
          <Icon name="lucide:circle-check" class="size-4 shrink-0 text-success" aria-hidden="true" />
          Enviada: pedido <span class="font-mono">{{ result.offline.sentOrderRef }}</span>
        </p>
        <p class="text-sm text-muted-foreground">A nota fiscal segue o caminho de sempre.</p>
      </template>
      <template v-else>
        <p class="flex items-center gap-2 text-sm font-semibold">
          <Icon name="lucide:wifi-off" class="size-4 shrink-0" aria-hidden="true" />
          Venda guardada neste dispositivo
        </p>
        <p class="text-sm text-muted-foreground">
          É enviada sozinha quando a conexão voltar. A nota fiscal sai depois do envio.
        </p>
      </template>
    </div>

    <!-- LEITURA DE VOLTA da encomenda: como e quando, ditos em voz alta antes
         de desligar o telefone. É a última chance de pegar um "era sábado, não
         sexta" — depois disso o combinado só existe no Gestor. -->
    <div
      v-if="readback"
      class="grid w-full max-w-md gap-2 rounded-md border bg-card p-4 text-left"
      data-order-readback
      role="status"
    >
      <p class="text-xs font-medium uppercase tracking-wide text-muted-foreground">Confirme com o cliente</p>
      <p v-if="readback.fulfillment" class="flex items-center gap-2 text-base font-semibold">
        <Icon :name="readback.fulfillment.startsWith('Entrega') ? 'lucide:bike' : 'lucide:store'" class="size-5 shrink-0 text-muted-foreground" />
        {{ readback.fulfillment }}
      </p>
      <p v-if="readback.schedule" class="flex items-center gap-2 text-base font-semibold">
        <Icon name="lucide:calendar-clock" class="size-5 shrink-0 text-muted-foreground" />
        {{ readback.schedule }}
      </p>
    </div>

    <!-- TROCO — o herói da tela quando existe. `aria-live` anuncia o valor. -->
    <div v-if="changeDisplay" class="grid justify-items-center gap-1" aria-live="polite" role="status">
      <p class="text-sm font-medium uppercase tracking-wide text-muted-foreground">Troco</p>
      <p class="text-7xl font-bold tabular-nums tracking-tight text-primary md:text-8xl">{{ changeDisplay }}</p>
      <p class="text-sm text-muted-foreground">Confira o troco antes de seguir para a próxima venda.</p>
    </div>
    <!-- TROCO A SEPARAR — cobrança na entrega/retirada: o dinheiro ainda não
         entrou, o troco é o que sai com o entregador. Nem herói, nem trava. -->
    <p v-else-if="courierChange" class="text-sm text-muted-foreground" data-courier-change>
      {{ courierChange }}
    </p>

    <!-- O dinheiro da venda do TABLET esperando a gaveta do Balcão (o cartão
         "Abrir gaveta do Balcão"). Quem preenche é a página: a gaveta é do
         caixa, não da tela de resultado. -->
    <slot name="drawer" />

    <!-- NFC-e FALHOU — a venda existe, a nota não. Dito aqui, e não num toast
         que some: o próximo passo mora nas Últimas vendas (reenfileirar). -->
    <div
      v-if="danfe?.kind === 'failed'"
      class="grid w-full max-w-md gap-1 rounded-md border border-destructive/40 bg-destructive/5 p-4 text-left"
      role="alert"
      data-fiscal-failed
    >
      <p class="text-sm font-semibold text-destructive">{{ danfe.label }}</p>
    </div>

    <!-- COBRANÇA NÃO CRIADA. O caminho que não tinha tela: o pedido está de pé
         e o dinheiro não foi cobrado. Ela diz o que aconteceu e o que fazer, e
         segura a tela (o auto-avanço e o Enter estão desligados aqui). -->
    <div
      v-if="chargeFailed"
      class="grid w-full max-w-md gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-4 text-left"
      role="alert"
    >
      <p class="text-sm font-semibold text-destructive">
        O pagamento não foi criado no gateway.
      </p>
      <p class="text-sm text-muted-foreground">
        {{ result.payment?.amountDisplay }} em
        {{ result.payment?.method === 'pix' ? 'Pix' : result.payment?.method === 'link' ? 'link de pagamento' : 'cartão' }}
        segue <strong class="text-foreground">em aberto</strong>. Receba de outra forma e acerte o
        pedido no Gestor. Não trate esta venda como paga.
      </p>
    </div>

    <!-- Pix VENCIDO: o aviso da tela, com o botão que resolve (o pedido no
         Gestor, onde o pagamento se acerta). Segura a tela como a cobrança não
         criada: o auto-avanço e o Enter já não correm com o Pix sem pagar. -->
    <div
      v-if="pixExpired"
      class="grid w-full max-w-md gap-3 rounded-md border border-warning/40 bg-warning/5 p-4 text-left"
      role="alert"
      data-sale-result-pix-expired
    >
      <div class="grid gap-1">
        <p class="flex items-center gap-2 text-sm font-semibold">
          <Icon name="lucide:clock-alert" class="size-4 shrink-0 text-warning" aria-hidden="true" />
          O Pix não foi confirmado.
        </p>
        <p class="text-sm text-muted-foreground">
          {{ result.payment?.amountDisplay }} segue em aberto. Receba de outra forma e acerte o pagamento no pedido.
        </p>
      </div>
      <NuxtButton
        v-if="result.nextUrl"
        color="neutral" variant="outline" size="md"
        class="justify-self-start gap-1.5"
        :href="result.nextUrl"
        v-bind="attrsFor(result.nextUrl)"
      >
        <Icon name="lucide:external-link" class="size-4" />
        Abrir o pedido no Gestor
      </NuxtButton>
    </div>

    <!-- Prova digital: QR Pix grande + status vivo do polling, ou o link do
         checkout do cartão (mesmo componente do fluxo de pagamento). -->
    <PosPaymentResult
      v-if="result.payment?.hasProof"
      :proof="result.payment"
      :status="pixStatus"
      :resending="resendingLink"
      :delivery="result.paymentDelivery"
      large
      class="w-full max-w-md text-left"
      @payment-notice="emit('paymentNotice', $event)"
    />

    <!-- Hierarquia única de ações (mesma disciplina do checkout): UM CTA
         primário; secundárias como botões UNIFORMES do mesmo peso; terciárias
         discretas porém alinhadas no mesmo grupo — nada de botão e link soltos
         disputando a mesma linha. Os handlers são os de sempre (agente do balcão). -->
    <div class="grid justify-items-center gap-3">
      <!-- CTA dominante -->
      <!-- Na encomenda o CTA é a próxima encomenda; o F2 (volta às comandas)
           desce para as terciárias, com a tecla à vista. -->
      <NuxtButton size="xl" class="h-14 min-w-64 gap-2 text-base" data-sale-result-next @click="onPrimary">
        {{ ctaLabel }}
        <OperatorKbd v-if="!isOrder" variant="inverse" aria-hidden="true">F2</OperatorKbd>
      </NuxtButton>
      <p v-if="countdown > 0" class="text-xs text-muted-foreground" role="status">
        Nova venda em {{ countdown }}s · toque em qualquer lugar para ficar
      </p>
      <p v-else-if="pixPending" class="text-xs text-muted-foreground">
        O Pix segue aguardando: ao sair, ele vira um aviso no topo até confirmar.
      </p>
      <p v-else-if="enterHint" class="text-xs text-muted-foreground">Enter também avança.</p>

      <!-- Secundárias: só PAPEL, na ordem em que sai. Via Recibo vai para a
           mão do cliente agora; Via Pedido acompanha a encomenda até o dia; a
           nota fecha a fila, porque é a última a existir (na encomenda, sai na
           retirada). Navegar para outro app não é papel e desce para as
           terciárias. -->
      <div class="flex flex-wrap items-center justify-center gap-2">
        <!-- ENCOMENDA: a Via Pedido vem primeiro, é o papel que segue com ela. -->
        <NuxtButton
          v-if="isOrder"
          color="neutral" variant="outline" size="md" class="gap-1.5"
          :disabled="printingTicket"
          data-sale-result-ticket
          @click="emit('printTicket')"
        >
          <Icon name="lucide:printer" class="size-4" />
          {{ orderTicketLabel(Boolean(printingTicket)) }}
        </NuxtButton>
        <NuxtButton color="neutral" variant="outline" size="md" class="gap-1.5" :disabled="printingReceipt" @click="emit('printReceipt')">
          <Icon name="lucide:printer" class="size-4" />
          Via Recibo
        </NuxtButton>
        <!-- A DANFE só é botão vivo quando a nota EXISTE. Na fila, o botão
             fica desabilitado e a impressão automática o promove quando o 409
             da bobina vira 200; aguardando pagamento, a frase diz o quando. -->
        <NuxtButton
          v-if="danfe?.kind === 'print' || danfe?.kind === 'queued'"
          color="neutral" variant="outline" size="md" class="gap-1.5"
          :disabled="printingDanfe || danfe.kind === 'queued'"
          :aria-busy="danfe.kind === 'queued' ? 'true' : undefined"
          data-danfe-action
          @click="emit('printDanfe')"
        >
          <Icon :name="danfe.kind === 'queued' ? 'lucide:loader-circle' : 'lucide:printer'" class="size-4" :class="danfe.kind === 'queued' ? 'animate-spin' : ''" />
          {{ danfe.label }}
        </NuxtButton>
        <p
          v-else-if="danfe?.kind === 'awaiting_payment' || danfe?.kind === 'awaiting_handoff'"
          class="inline-flex h-8 items-center gap-1.5 px-2 text-xs text-muted-foreground"
          data-danfe-awaiting
        >
          <Icon name="lucide:clock" class="size-4" />
          {{ danfe.label }}
        </p>
      </div>
      <div
        v-for="paper in paperLines"
        :key="paper.kind"
        class="flex flex-wrap items-center justify-center gap-2 text-sm"
        :class="paper.line.tone === 'failed' ? 'text-destructive' : paper.line.tone === 'check' ? 'text-warning' : 'text-muted-foreground'"
        :role="paper.line.tone === 'failed' ? 'alert' : 'status'"
        v-bind="{ [`data-${paper.kind}-paper`]: paper.line.tone }"
      >
        <Icon
          :name="paper.line.tone === 'failed' ? 'lucide:circle-alert' : paper.line.tone === 'check' ? 'lucide:triangle-alert' : 'lucide:printer'"
          class="size-4"
        />
        <span>{{ paper.line.text }}</span>
        <!-- Papel que não saiu ou que a impressora não confirma: o gesto mora na linha. -->
        <NuxtButton
          v-if="paper.line.tone === 'failed' || paper.line.tone === 'check'"
          color="neutral" variant="outline" size="md"
          :disabled="paper.busy"
          @click="paper.reprint()"
        >
          Imprimir de novo
        </NuxtButton>
      </div>

      <!-- Terciárias: discretas, alinhadas num único grupo -->
      <div class="flex flex-wrap items-center justify-center gap-2">
        <NuxtButton
          v-if="isOrder"
          color="neutral" variant="ghost"
          size="md"
          class="gap-1.5 text-muted-foreground hover:text-foreground"
          data-sale-result-to-tabs
          @click="onToTabs"
        >
          <Icon name="lucide:layout-grid" class="size-4" />
          Voltar às comandas
          <OperatorKbd aria-hidden="true">F2</OperatorKbd>
        </NuxtButton>
        <NuxtButton
          v-if="result.salesMode === 'order'"
          color="neutral" variant="ghost"
          size="md"
          class="gap-1.5 text-muted-foreground hover:text-foreground"
          :href="result.nextUrl"
          v-bind="attrsFor(result.nextUrl)"
        >
          <Icon name="lucide:external-link" class="size-4" />
          Abrir o pedido no Gestor
        </NuxtButton>
        <NuxtButton
          v-if="danfe?.kind === 'print' && danfeScreenUrl"
          color="neutral" variant="ghost"
          size="md"
          class="gap-1.5 text-muted-foreground hover:text-foreground"
          :href="danfeScreenUrl"
          target="_blank" rel="noopener"
        >
          <Icon name="lucide:eye" class="size-4" />
          Ver a nota
        </NuxtButton>
        <!-- Cancelar é EXCEÇÃO, não fluxo: entrada discreta que abre a
             confirmação destrutiva com desafio de PIN gerencial. -->
        <NuxtButton
          v-if="canCancel && !offline"
          color="neutral" variant="ghost"
          size="md"
          class="gap-1.5 text-muted-foreground hover:text-destructive"
          @click="emit('cancelSale')"
        >
          <Icon name="lucide:undo-2" class="size-4" />
          {{ isOrder ? "Cancelar encomenda" : "Cancelar venda" }}
        </NuxtButton>
      </div>
    </div>
  </section>
</template>
