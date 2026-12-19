<script setup lang="ts">
import type { POSFulfillmentOptionProjection, SavedAddressProjection } from "~/types/pos";
import type { ScheduleWindow } from "~/presentation/schedule";
import {
  firstPendingStep,
  nextOrderSetupStep,
  orderSetupStepEnabled,
  orderSetupSteps,
  type OrderSetupIssue,
  type OrderSetupStepKey,
} from "~/presentation/orderSetup";
import { globalKeysBlocked } from "~/utils/keyboardGuard";

// O ASSISTENTE DA ENCOMENDA. Uma etapa por vez, na ordem da regra: cliente,
// data, recebimento e endereço (só na entrega). "Para quando" vem em segundo
// porque é a data que diz o que a casa pode prometer (decisão do dono,
// 19/11/2026, #2754). O molde é o do `CampaignForm` do Marketing: trilha de
// etapas com `aria-current="step"`, uma seção visível por vez (`v-show`, para
// nada perder estado ao ir e voltar) e o rodapé "Etapa X de N" com Voltar e
// Continuar.
//
// A PRONTIDÃO NÃO É DESTE COMPONENTE. Ele recebe o `issue` de
// `orderSetupIssue` (o mesmo que o servidor cobra em `validate_sales_mode`) e
// só o traduz em etapas (`presentation/orderSetup`). Por isso as invalidações
// chegam sem código aqui: o cliente sai, a etapa 1 volta a ser a vez; a
// retirada vira entrega sem endereço, a etapa do endereço aparece pendente.
//
// O ASSISTENTE PERGUNTA NO PRÓPRIO CARTÃO (P2-8 do laudo de 16/11). Recebimento
// e data eram um botão que abria um diálogo por cima do assistente; agora a
// escolha mora na etapa: Retirada ou Entrega são as duas opções da etapa (o
// `PosFulfillmentChoice`, a mesma peça do diálogo Recebimento), e o
// dia e o horário são o `PosSchedulePicker` (a mesma peça do diálogo "Quando" e
// do reagendar), montado aqui sem moldura. O cliente é a busca de cliente do
// cabeçalho sem a moldura do diálogo (#2578): a página a põe no slot `customer`, e
// o Continuar da etapa a conclui (grava o que foi editado) e segue. O endereço JÁ CADASTRADO se
// escolhe aqui mesmo, numa lista de linha inteira com o padrão já marcado (Enter
// aceita e segue, as setas trocam); o endereço NOVO é o formulário de entrega
// (busca por CEP, campos, mapa e taxa) sem a moldura do diálogo, no slot `address`, e
// o "Montar encomenda" o conclui só com o endereço completo (#2578).
const props = defineProps<{
  issue: OrderSetupIssue;
  /** Entrega escolhida: só então o endereço é etapa. */
  delivery?: boolean;
  itemCount?: number;
  scheduleLabel: string;
  /** A janela combinada. Vazia = horário a combinar (trocar o dia a limpa). */
  scheduleWindow?: string;
  loading: boolean;
  /** As formas de receber que a loja oferece (retirada, entrega). */
  fulfillmentOptions?: POSFulfillmentOptionProjection[];
  /** A forma já escolhida pelo operador; vazia enquanto ele não escolheu. */
  chosenFulfillment?: "pickup" | "delivery" | "";
  /** Os endereços já cadastrados do cliente (o padrão primeiro). */
  savedAddresses?: SavedAddressProjection[];
  /** Qual deles é o da entrega em edição ("" quando nenhum). */
  chosenAddress?: string;
  /** O endereço da entrega em edição, numa linha ("" enquanto não há). */
  addressSummary?: string;
  /** O endereço acabou de ser tirado da entrega e ainda dá para devolver. */
  canRestoreAddress?: boolean;
  /** O dia e a janela escolhidos (vazios até o operador escolher). */
  scheduleDate?: string;
  scheduleTimeSlot?: string;
  /** O que o `PosSchedulePicker` precisa: a mesma resposta do diálogo "Quando". */
  schedule?: {
    today: string;
    availableDates: string[];
    maxDate: string;
    windows: ScheduleWindow[];
    bottleneckName: string;
    readyAt: string;
    pending: boolean;
    failed: boolean;
  };
}>();
const emit = defineEmits<{
  /** Um endereço do cadastro, escolhido na lista. */
  pickAddress: [SavedAddressProjection];
  /** Tira o endereço da entrega em edição (o cadastro do cliente não muda). */
  clearAddress: [];
  /** Desfaz o tirar: o endereço volta para a entrega. */
  restoreAddress: [];
  /** Retirada ou entrega, escolhida no cartão. */
  pickFulfillment: ["pickup" | "delivery"];
  /** A etapa da data ficou à vista: a agenda precisa ser buscada. */
  schedule: [];
  "update:scheduleDate": [string];
  "update:scheduleTimeSlot": [string];
  complete: [];
}>();

const steps = computed(() => orderSetupSteps(props.issue, Boolean(props.delivery)));
const current = ref<OrderSetupStepKey>(firstPendingStep(steps.value));
const currentIndex = computed(() => Math.max(0, steps.value.findIndex((step) => step.key === current.value)));
const currentStep = computed(() => steps.value[currentIndex.value]!);
let currentWasReady = currentStep.value.ready;

// A regra mudou (o operador escolheu num diálogo, ou desfez algo). Quem decide
// para onde ir é `nextOrderSetupStep`; o foco só anda quando o diálogo fecha
// (`focusCurrent`, chamado pela página), para não puxar o foco de trás dele.
watch(steps, (next, previous) => {
  const hasAddress = (list: typeof next) => list.some((step) => step.key === "address");
  current.value = nextOrderSetupStep({
    steps: next,
    current: current.value,
    wasReady: currentWasReady,
    addressIsNew: hasAddress(next) && !hasAddress(previous),
  });
  currentWasReady = next.find((step) => step.key === current.value)?.ready ?? false;
});

// A data só se escolhe com a agenda na mão: a etapa à vista pede a busca.
watch(current, (key) => {
  if (key === "schedule") emit("schedule");
}, { immediate: true });

// O GESTO QUE SEGUE TEM O FOCO (#2778). Respondida uma etapa, o foco do teclado
// está onde o operador age em seguida, sem Tab perdido: o assistente se completa
// do começo ao fim sem mouse. Quem move o foco é sempre o `useNextFocus`.
//   - ao chegar numa etapa, a escolha dela (o dia; Retirada/Entrega; o endereço
//     marcado; ou o botão da etapa);
//   - escolhido o horário, o Continuar: a etapa da data NÃO anda sozinha (o
//     operador confere o que escolheu e o Enter confirma, `STAYS_WHEN_READY`);
//   - escolhida a Retirada, a última etapa, o "Montar encomenda";
//   - escolhida a Entrega, o endereço padrão já marcado (a etapa do endereço).
const { reveal } = useNextFocus();
const focusKey = (key: OrderSetupStepKey) => `order-step-${key}`;
const hasSavedAddresses = computed(() => Boolean(props.savedAddresses?.length));
const root = useTemplateRef<HTMLElement>("root");
const addressListRef = ref<{ focusTarget: () => HTMLElement | null } | null>(null);
const fulfillmentChoiceRef = ref<{ focusTarget: () => HTMLElement | null } | null>(null);
// A busca de cliente do slot: quem chega na etapa cai na busca (ou no nome do cadastro),
// e o Continuar da etapa conclui por ela (grava o que foi editado e segue).
type CustomerPiece = { entry: () => HTMLElement | null; conclude: () => void; canConclude: boolean; concludePending: boolean };
const customerPiece = shallowRef<CustomerPiece | null>(null);
function bindCustomer(piece: unknown) {
  customerPiece.value = (piece as CustomerPiece | null) ?? null;
}
// O formulário do endereço novo, no slot: à vista sem endereço do cliente na lista, com um
// endereço digitado na hora, ou depois de "Informar outro endereço"; escolher um da
// lista o recolhe. Quem chega cai na busca, e quem conclui é o "Montar encomenda".
type AddressPiece = { entry: () => HTMLElement | null; conclude: () => void };
const addressPiece = shallowRef<AddressPiece | null>(null);
function bindAddress(piece: unknown) {
  addressPiece.value = (piece as AddressPiece | null) ?? null;
}
// O endereço da entrega em edição que não é nenhum da lista (foi digitado na hora): os
// da lista se dizem sozinhos, com a marcação; ele, no formulário do endereço novo.
const typedAddress = computed(() => (props.chosenAddress ? "" : (props.addressSummary || "").trim()));
const typingAddress = ref(false);
const addressInCard = computed(() => !hasSavedAddresses.value || typingAddress.value || Boolean(typedAddress.value));
// O dia escolhido, ou o primeiro que a casa aceita: o grupo de dias do kit tem
// uma parada de Tab só, e é nela que o foco cai.
const dayTabStop = () => root.value?.querySelector<HTMLElement>("[data-order-step='schedule'] [data-day-option][tabindex='0']") ?? null;
function focusCurrent() {
  const key = current.value;
  // Na etapa do endereço com lista, o foco cai no endereço marcado: o Enter
  // aceita e segue sem o operador procurar onde está.
  if (key === "address" && !addressInCard.value) {
    reveal(() => addressListRef.value?.focusTarget(), { align: "center" });
  } else if (key === "address") {
    reveal(() => addressPiece.value?.entry() ?? null, { align: "center" });
  } else if (key === "fulfillment") {
    reveal(() => fulfillmentChoiceRef.value?.focusTarget(), { align: "center" });
  } else if (key === "schedule" && dayTabStop()) {
    reveal(dayTabStop, { align: "center" });
  } else if (key === "customer" && customerPiece.value) {
    reveal(() => customerPiece.value?.entry() ?? null, { align: "center" });
  } else {
    reveal(focusKey(key));
  }
}
// Os dias chegam com a agenda, que a etapa da data à vista pede ao servidor: com o
// foco ainda no bloco da etapa (ele chegou antes da resposta), o foco desce para o
// dia assim que os dias aparecem.
watch(() => props.schedule?.today, (today, before) => {
  if (!today || before || current.value !== "schedule" || !import.meta.client) return;
  const block = root.value?.querySelector("[data-order-step='schedule']");
  if (block && document.activeElement === block) reveal(dayTabStop, { align: "center" });
}, { flush: "post" });
// Um botão do rodapé, só quando ele já age: botão desabilitado não recebe foco, e
// o pedido tenta de novo por alguns quadros até o carrinho responder.
function footerAction(name: "continue" | "complete") {
  return () => {
    const button = root.value?.querySelector<HTMLButtonElement>(`[data-order-${name}]`);
    return button && !button.disabled ? button : null;
  };
}
function focusContinue() {
  if (current.value === "schedule") reveal(footerAction("continue"), { align: "center" });
}
function pickFulfillment(ref: "pickup" | "delivery") {
  emit("pickFulfillment", ref);
  // A entrega leva à etapa do endereço (o `watch` de `current`, abaixo); a
  // retirada é a última etapa, e o que segue é montar a encomenda.
  if (ref === "pickup") reveal(footerAction("complete"), { align: "center" });
}
// O operador tocou em Entrega NO CARTÃO e a etapa do endereço chegou: o foco vai
// para ela (na lista, o endereço padrão já vem marcado, e o Enter aceita). Com
// um diálogo aberto por cima, quem move o foco é a página, quando ele fechar.
watch(current, (key, previous) => {
  if (key === "address" && previous === "fulfillment" && !globalKeysBlocked()) focusCurrent();
}, { flush: "post" });

// O diálogo "Quando" (chip da barra, F7) tem o seu próprio Confirmar: a data
// combinada lá não pede outro Continuar aqui. A página avisa quando ele fecha.
function scheduleConfirmed() {
  if (current.value !== "schedule" || !isReady("schedule")) return;
  current.value = firstPendingStep(steps.value);
  currentWasReady = isReady(current.value);
}

// A busca de cliente no cartão: o concluir dela (o Continuar; cadastro escolhido, criado ou
// salvo) segue para a próxima etapa que falta; uma pergunta dela (o contato já é de
// outro cadastro) traz a etapa de volta. A etapa não anda sozinha (`STAYS_WHEN_READY`).
function customerOpen(open: boolean) {
  if (open) {
    openCustomer();
    return;
  }
  // O cadastro recém-criado chega ao `issue` no próximo quadro da página.
  void nextTick(() => {
    if (current.value !== "customer" || !isReady("customer")) return;
    current.value = firstPendingStep(steps.value);
    currentWasReady = isReady(current.value);
    focusCurrent();
  });
}
/** O chip Cliente, o F6 e os desvios da página: a etapa 1, com o foco na busca. */
function openCustomer() {
  goToStep(0);
}
defineExpose({ focusCurrent, scheduleConfirmed, openCustomer });

function pickAddress(address: SavedAddressProjection) {
  typingAddress.value = false;
  emit("pickAddress", address);
}
function informOtherAddress() {
  typingAddress.value = true;
  focusCurrent();
}
// O endereço completo (Enter no último campo, ou o "Montar encomenda" que o conferiu):
// o carrinho responde no próximo quadro, e a etapa segue como o Enter da lista.
function addressOpen(open: boolean) {
  if (!open) void nextTick(acceptAddress);
}
function onComplete() {
  if (addressConcludes.value) addressPiece.value!.conclude();
  else emit("complete");
}

function goToStep(index: number) {
  if (!orderSetupStepEnabled(steps.value, index)) return;
  current.value = steps.value[index]!.key;
  currentWasReady = steps.value[index]!.ready;
  focusCurrent();
}
const isLast = computed(() => currentIndex.value === steps.value.length - 1);
// Na etapa Cliente com a busca no cartão, o Continuar é o concluir dela.
const customerConcludes = computed(() => current.value === "customer" && Boolean(customerPiece.value));
const canContinue = computed(() =>
  customerConcludes.value ? Boolean(customerPiece.value?.canConclude) : currentStep.value.ready,
);
function onContinue() {
  if (customerConcludes.value) customerPiece.value?.conclude();
  else goToStep(currentIndex.value + 1);
}
const allReady = computed(() => !props.issue);
// Com o formulário no cartão, o "Montar encomenda" age também com o endereço vazio: é ele
// que diz o que falta e leva ao campo, como o "Entrega neste endereço" do diálogo (O3).
const addressConcludes = computed(() => current.value === "address" && addressInCard.value && Boolean(addressPiece.value));
const canComplete = computed(() => allReady.value || (addressConcludes.value && props.issue === "address"));

// Enter no endereço marcado: o mesmo caminho do botão do rodapé.
function acceptAddress() {
  if (props.loading || !isReady("address")) return;
  if (!isLast.value) goToStep(currentIndex.value + 1);
  else if (allReady.value) emit("complete");
}
function isReady(key: OrderSetupStepKey) {
  return steps.value.find((step) => step.key === key)?.ready ?? false;
}
// O CARTÃO DA ETAPA É UM `NuxtCard` outline (D1), o fundo de cartão do kit (`bg-card`),
// o mesmo do diálogo. O campo do Nuxt UI leva o próprio fundo (`outline`, `bg-default`,
// o da página) e só se lê como campo sobre o cartão: num `div` sem fundo, a busca e os
// campos do endereço tinham a cor do chão, e o tom da etapa pendente os deixava mais
// claros que o bloco (dono, 19/12/2026). O contorno diz o estado: pendente ou pronta.
const stepUi = (key: OrderSetupStepKey) => ({
  root: `scroll-mt-4 outline-none ${isReady(key) ? "ring-success/40" : "ring-primary"}`,
  body: "grid gap-3",
});

// "Hoje, o quanto antes" já diz; um dia futuro sem janela, não.
const windowPending = computed(() => !props.scheduleWindow?.trim() && !props.scheduleLabel.includes("o quanto antes"));
</script>

<template>
  <div data-order-entry-scroll class="h-full min-h-0 overflow-y-auto">
    <!-- O ASSISTENTE ROLA NO PRÓPRIO ESPAÇO (#2776). Ele ocupa o lugar da grade de
         produtos, que rola sozinha, e quem está acima corta o que passa da borda: com
         quatro endereços do cliente a 1366x768, Voltar e "Montar encomenda" ficavam
         abaixo da tela, sem rolagem que os alcançasse. A dica "tem mais abaixo"
         (`MoreBelow`) avisa enquanto o pé não está à vista. -->
    <section ref="root" class="mx-auto grid w-full max-w-2xl gap-5 p-4 md:p-8" aria-label="Preparar encomenda">
      <div class="grid gap-1">
        <h1 class="text-xl font-semibold">{{ itemCount ? "Preparar encomenda" : "Nova encomenda" }}</h1>
        <p class="text-sm text-muted-foreground">Combine quem recebe, para quando e como. Depois, monte o pedido.</p>
      </div>
      <p v-if="itemCount" class="rounded-md border bg-muted/30 px-3 py-2 text-sm">{{ itemCount }} {{ itemCount === 1 ? "item preservado" : "itens preservados" }}. Complete os dados para continuar.</p>

      <nav aria-label="Etapas da encomenda">
        <ol class="grid gap-1 rounded-lg border bg-muted/30 p-1" :style="{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }">
          <li v-for="(step, index) in steps" :key="step.key">
            <NuxtButton
              color="neutral"
              variant="ghost"
              data-order-step-nav
              class="flex min-h-8 w-full items-center justify-center gap-2 rounded-md px-2 text-xs font-medium transition sm:justify-start"
              :class="step.key === current ? 'bg-background text-foreground shadow-sm' : step.ready ? 'text-success' : 'text-muted-foreground'"
              :disabled="loading || !orderSetupStepEnabled(steps, index)"
              :aria-current="step.key === current ? 'step' : undefined"
              :aria-label="`${index + 1}. ${step.label}${step.ready ? ', pronta' : ''}`"
              @click="goToStep(index)"
            >
              <span
                class="grid size-6 shrink-0 place-items-center rounded-full border text-xs"
                :class="step.key === current ? 'border-primary bg-primary text-primary-foreground' : step.ready ? 'border-success text-success' : 'border-border'"
              >
                <Icon v-if="step.ready" name="lucide:check" class="size-3.5" />
                <template v-else>{{ index + 1 }}</template>
              </span>
              <span class="hidden truncate text-left sm:inline">{{ step.label }}</span>
            </NuxtButton>
          </li>
        </ol>
      </nav>

      <!-- Uma seção por etapa, todas montadas: `v-show`, nunca `v-if`. -->
      <NuxtCard v-show="current === 'customer'" data-order-step="customer" :data-focus-target="focusKey('customer')" :ui="stepUi('customer')">
        <h2 class="font-medium">Quem é o cliente?</h2>
        <p class="text-sm text-muted-foreground">Quem vai receber ou buscar. É o contato se algo mudar até a data.</p>
        <slot name="customer" :active="current === 'customer'" :bind="bindCustomer" :open="customerOpen" :conclude-target="footerAction('continue')" />
      </NuxtCard>

      <NuxtCard v-show="current === 'schedule'" data-order-step="schedule" :data-focus-target="focusKey('schedule')" :ui="stepUi('schedule')">
        <h2 class="font-medium">Para quando?</h2>
        <p class="text-sm text-muted-foreground">{{ isReady('schedule') ? scheduleLabel : "Escolha o dia e o horário: é o que a casa promete ao cliente." }}</p>
        <PosSchedulePicker
          v-if="schedule"
          :today="schedule.today"
          :date="scheduleDate || ''"
          :time-slot="scheduleTimeSlot || ''"
          :available-dates="schedule.availableDates"
          :max-date="schedule.maxDate"
          :windows="schedule.windows"
          :bottleneck-name="schedule.bottleneckName"
          :ready-at="schedule.readyAt"
          :pending="schedule.pending"
          :failed="schedule.failed"
          day-label="Dia da encomenda"
          @update:date="emit('update:scheduleDate', $event)"
          @update:time-slot="emit('update:scheduleTimeSlot', $event)"
          @time-chosen="focusContinue"
        />
        <p v-if="isReady('schedule') && windowPending" data-schedule-window-pending class="text-sm text-muted-foreground">Horário a combinar.</p>
      </NuxtCard>

      <NuxtCard v-show="current === 'fulfillment'" data-order-step="fulfillment" :data-focus-target="focusKey('fulfillment')" :ui="stepUi('fulfillment')">
        <h2 class="font-medium">Entrega ou retirada?</h2>
        <!-- A mesma peça do diálogo Recebimento (#2815): o rádio cheio, a borda e o
             fundo da casa no escolhido, e o estado em `aria-checked`. -->
        <PosFulfillmentChoice
          ref="fulfillmentChoiceRef"
          data-order-fulfillment-options
          :options="fulfillmentOptions || []"
          :chosen="chosenFulfillment || ''"
          :disabled="loading"
          @pick="pickFulfillment"
        />
      </NuxtCard>

      <NuxtCard v-show="current === 'address'" data-order-step="address" :data-focus-target="focusKey('address')" :ui="stepUi('address')">
        <h2 class="font-medium">Onde entregar?</h2>
        <template v-if="hasSavedAddresses">
          <PosSavedAddressList
            ref="addressListRef"
            :addresses="savedAddresses || []"
            :selected="chosenAddress || ''"
            :disabled="loading"
            @pick="pickAddress"
            @accept="acceptAddress"
          />
          <p v-if="!isReady('address') && !canRestoreAddress" class="text-sm text-muted-foreground">Escolha um endereço do cliente ou informe outro.</p>
        </template>
        <p v-else-if="!canRestoreAddress && !isReady('address')" class="text-sm text-muted-foreground">Falta o endereço de entrega.</p>
        <!-- O endereço acabou de sair DESTA entrega: a frase diz o alcance (o
             cadastro não mudou) e o Desfazer mora ao lado, na própria etapa. -->
        <p v-if="canRestoreAddress && !addressInCard" class="text-sm" role="status" data-order-address-removed>Endereço tirado desta entrega. O cadastro do cliente não mudou.</p>
        <!-- O endereço novo, na própria etapa (sem diálogo): a busca, os campos, o mapa e a taxa. -->
        <slot v-if="addressInCard" name="address" :active="current === 'address'" :bind="bindAddress" :open="addressOpen" />
        <div v-else class="flex flex-wrap gap-2">
          <NuxtButton
            color="neutral"
            variant="outline"
            :disabled="loading"
            data-order-address-other
            @click="informOtherAddress"
          >Informar outro endereço</NuxtButton>
          <NuxtButton
            v-if="canRestoreAddress"
            color="neutral"
            variant="ghost"
            :disabled="loading"
            data-order-address-restore
            @click="emit('restoreAddress')"
          >Desfazer</NuxtButton>
          <!-- Contorno, como o vizinho: no celular os dois quebram em linhas, e as
               bordas batem uma com a outra e com a lista de cima. -->
          <NuxtButton
            v-if="isReady('address')"
            color="neutral"
            variant="outline"
            :disabled="loading"
            title="O endereço continua no cadastro do cliente"
            data-order-address-clear
            @click="emit('clearAddress')"
          >Tirar o endereço desta entrega</NuxtButton>
        </div>
      </NuxtCard>

      <!-- O rodapé mede a si mesmo (`@container`), não a janela: no rodapé estreito
           (o celular) a etapa ganha linha própria acima de Voltar e do botão que
           segue; espremida entre os dois, "Etapa 3 de 3: Recebimento" quebrava em
           três linhas e encostava no botão (#2827). Com 32rem de rodapé ou mais (o
           balcão), uma linha só: Voltar, a etapa e o botão, como sempre. -->
      <div data-order-footer class="@container flex flex-wrap items-center gap-x-2 gap-y-3 border-t pt-4">
        <NuxtButton v-if="currentIndex > 0" variant="outline" :disabled="loading" @click="goToStep(currentIndex - 1)">Voltar</NuxtButton>
        <span data-order-footer-step class="order-first basis-full text-center text-xs text-muted-foreground @lg:order-none @lg:min-w-0 @lg:flex-1 @lg:basis-auto" role="status">Etapa {{ currentIndex + 1 }} de {{ steps.length }}: {{ currentStep.label }}</span>
        <NuxtButton v-if="!isLast" data-order-continue class="ml-auto" :loading="customerConcludes && customerPiece?.concludePending" :disabled="loading || !canContinue" @click="onContinue">Continuar</NuxtButton>
        <NuxtButton v-else data-order-complete class="ml-auto" :disabled="loading || !canComplete" @click="onComplete">Montar encomenda <Icon name="lucide:arrow-right" class="ml-2 size-4" /></NuxtButton>
      </div>
    </section>
    <MoreBelow contained />
  </div>
</template>
