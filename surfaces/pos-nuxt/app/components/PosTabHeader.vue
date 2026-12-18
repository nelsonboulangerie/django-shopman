<script setup lang="ts">
// Tab header (Arc 5 · context bar) — the open tab's header, lifted out of the
// ticket panel into the top context bar so the cart keeps its vertical room for
// line items + numpad. Owns the renameable tab number, the customer chip +
// sheet, and "liberar comanda" (with confirmation). It renders
// what the read-side hands it and emits intent; the shell resolves the commands.
import type { POSCustomerLookupProjection, POSCustomerSearchResult, POSSeatingSpotOption } from "~/types/pos";
import type { CustomerDecision, ServerConflictCandidate } from "~/presentation/customerDecision";
import { renameRefusal, sanitizeTabRef } from "~/presentation/tabBoard";
import { tabTitleView } from "~/presentation/tabTitle";

const props = defineProps<{
  salesMode?: "counter" | "order";
  tabDisplay: string;
  /** O número da comanda ("1007"); vira o "#1007" pequeno quando ela tem nome. */
  tabNumber?: string;
  /** Hora em que a comanda abriu ("21:48"), lida no tablet ("aberta 21:48"). */
  openedAt?: string;
  /** O rastro (dono, T1=1): "Transf. da #13" no selo, "Transferida da comanda #13" na dica. */
  transferredFrom?: { label: string; title: string } | null;
  /** As mesas do Salão de hoje: ao renomear, escolher uma com um toque (vínculo
   *  OPCIONAL comanda × mesa, dono 04/10/2026). */
  seatingSpots?: POSSeatingSpotOption[];
  /** A mesa vinculada a esta comanda ("" = sem mesa). */
  seatingSpotRef?: string;
  /** Mesas já com outra comanda aberta (não se escolhe a mesma duas vezes). */
  occupiedSpotRefs?: string[];
  hasOpenTab: boolean;
  canRename: boolean;
  customerName: string;
  customerPhone: string;
  customerTaxId: string;
  customerEmail: string;
  customerLookup: POSCustomerLookupProjection | null;
  lookupBusy: boolean;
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
  /** No checkout a barra vira só LEITURA dos fatos do pedido: liberar a comanda
   *  e renomeá-la no meio de um pagamento é ação que não pertence ali. */
  readOnly?: boolean;
  /** Como o cliente recebe: decidido na abertura, revisto de relance aqui. */
  fulfillmentType: "pickup" | "delivery";
  /** No balcão: comer aqui ou levar (#3193). Na encomenda, quem fala é o recebimento. */
  counterService?: "here" | "to_go";
  /** O rótulo já resolvido ("Entrega · Centro"), que a página monta. */
  fulfillmentLabel: string;
  /** Quando o cliente quer o pedido: "Para hoje", "qui, 10/09, 10:00 às 10:30". */
  scheduleLabel: string;
  /** O pedido é para outro dia — muda o ícone e o realce do botão. */
  scheduled: boolean;
  /** Há linha JÁ DISPARADA para a cozinha nesta comanda. Liberar a comanda
   *  cancela os tickets no KDS (`clear_pos_tab` → `cancel_tickets_for_session`),
   *  e o aviso precisa dizer isso: quem lê "descarta este atendimento" pensa em
   *  apagar itens de uma tela, e o que acontece é um ticket sumindo do fogão
   *  com alguém de mão na massa. */
  hasFiredItems?: boolean;
  /** O horário escolhido virou impossível (item lançado depois da escolha). */
  scheduleConflict?: boolean;
  scheduleConflictReason?: string;
  /** A encomenda exige um cliente e ainda não há nenhum. O chip PULSA em vez de
   *  a tela abrir mais um aviso: o lugar de identificar o cliente já está na
   *  barra, visível o tempo todo — o que faltava era ele CHAMAR. */
  customerRequired?: boolean;
  /** O cliente não troca aqui (edição de encomenda): o chip só LÊ, e esta é a
   *  frase do porquê, que sobe no toque em vez de abrir o modal. */
  customerLockedReason?: string;
  /** A encomenda por combinar pergunta o cliente no cartão do assistente (#2578): o
   *  chip pede a etapa (`openCustomer`) em vez de abrir o diálogo por cima dela. */
  customerInline?: boolean;
  /** Sem o título da comanda na barra (edição de encomenda): o cabeçalho da tela
   *  já diz "Editando a encomenda PDV-…", e repetir a ref aqui espremia os chips. */
  hideTitle?: boolean;
  /** Sem o seletor Balcão/Encomenda (edição de encomenda): a encomenda continua
   *  encomenda, e um botão que nunca troca nada não fica na tela. */
  hideSalesModes?: boolean;
  /** Os limites do nome da comanda (do canal): o campo diz na hora, em vez de o
   *  servidor recusar depois ("Mesa 7/8"; beta test de 05/11/2026, PDV2-21). */
  tabMaxLength?: number;
  tabDisallowedChars?: string[];
  loading: boolean;
}>();

const emit = defineEmits<{
  "update:customerName": [string];
  "update:customerPhone": [string];
  "update:customerTaxId": [string];
  "update:customerEmail": [string];
  salesModeChange: ["counter" | "order"];
  /** Novo nome; e, quando veio de uma mesa tocada, o ref dela ("" = sem mesa). */
  rename: [name: string, seatingSpotRef?: string];
  clear: [];
  clearCustomer: [];
  lookupCustomer: [];
  resolveCustomer: [done: (saved: boolean) => void];
  decisionConfirm: [ownerRef?: string];
  decisionCancel: [];
  decisionMerge: [candidate?: ServerConflictCandidate];
  /** LIBERAR o contato preso num cadastro desativado. */
  decisionRelease: [value: string];
  decisionPick: [ServerConflictCandidate];
  search: [string];
  selectResult: [POSCustomerSearchResult];
  applyCustomerFavorite: [];
  repeatCustomerLastOrder: [];
  /** Um padrão do cliente virado no modal: vale nesta venda, na hora. */
  applyPreference: [key: "cpf_na_nota" | "email_receipt", value: boolean];
  openFulfillment: [];
  /** No balcão, os dois chips "Consumir aqui" e "Para levar" (#3193). */
  counterServiceChange: ["here" | "to_go"];
  openSchedule: [];
  /** Só em `readOnly` (checkout): quem tem o modal do cliente ali é a tela de
   *  pagamento — a dela carrega a parte fiscal. Dois modais de Cliente na mesma
   *  tela seria a duplicação que esta barra veio justamente desfazer. E em
   *  `customerInline`: a etapa Cliente do assistente da encomenda. */
  openCustomer: [];
  customerClosed: [];
  /** Toque no chip com o cliente travado (`customerLockedReason`). */
  customerLocked: [reason: string];
}>();

// No balcão, o recebimento são DOIS chips (#3193, opção A do dono): comer aqui ou
// levar. A encomenda não mora mais aqui: ela fica no seletor de modo.
const COUNTER_SERVICES = [
  { ref: "here", label: "Consumir aqui", icon: "lucide:utensils" },
  { ref: "to_go", label: "Para levar", icon: "lucide:shopping-bag" },
] as const;

const currentService = computed(() => props.counterService || "here");
// Tocar no chip ligado troca para o outro: na barra estreita ele é o único à vista.
const otherService = computed(() => (currentService.value === "here" ? "to_go" : "here"));

const SALES_MODES = [
  { ref: "counter", label: "Balcão", icon: "lucide:store" },
  { ref: "order", label: "Encomendas", icon: "lucide:calendar-clock" },
] as const;

// "Mesa 6" grande e "#1007" pequeno (v4): o nome é como a mesa chama, o número é
// a referência do balcão e do cupom. Sem nome próprio, o número é o título.
const title = computed(() => tabTitleView(props.tabDisplay, props.tabNumber || ""));
// Toque não tem teclado: nenhuma tecla impressa (SPEC4 §7).
const coarsePointer = useMediaQuery("(pointer: coarse)");
// O tamanho dos controles da barra no conjunto mínimo: `md` no mouse, `xl` no toque.
const controlSize = computed(() => (coarsePointer.value ? "xl" : "md"));
const isCounter = computed(() => (props.salesMode || "counter") === "counter");
const renaming = ref(false);
const renameValue = ref("");
function startRename() {
  renameHint.value = "";
  renameValue.value = props.tabDisplay || "";
  renaming.value = true;
}
const renameHint = ref("");
function onRenameInput(value: unknown) {
  const typed = String(value ?? "");
  const disallowed = props.tabDisallowedChars || [];
  const clean = sanitizeTabRef(typed, { maxLength: props.tabMaxLength || 64, disallowedChars: disallowed });
  renameValue.value = clean;
  renameHint.value = renameRefusal(typed, clean, disallowed);
}
function confirmRename() {
  renameHint.value = "";
  const next = renameValue.value.trim();
  renaming.value = false;
  if (next && next !== (props.tabDisplay || "")) emit("rename", next);
}
function cancelRename() {
  renaming.value = false;
}
/** Tocar a mesa dá à comanda o nome dela e o vínculo, num gesto só. */
function pickSpot(spot: POSSeatingSpotOption) {
  renaming.value = false;
  emit("rename", spot.label, spot.ref);
}
function clearSpot() {
  renaming.value = false;
  emit("rename", props.tabDisplay || props.tabNumber || "", "");
}
const occupied = computed(() => new Set(props.occupiedSpotRefs || []));
function onRenameKeydown(event: KeyboardEvent) {
  if (event.key === "Enter") {
    event.preventDefault();
    confirmRename();
  } else if (event.key === "Escape") {
    event.preventDefault();
    cancelRename();
  }
}

// The customer picker is the shared PosCustomerModal (full-screen, picker-first).
const customerSheetOpen = ref(false);
const customerSeed = ref("");
// F6 no shell abre o mesmo modal que o chip de cliente abre. `seed`: a busca da
// venda passou o que o operador digitou ("Buscar cliente “Maria”").
function openCustomerSheet(seed = "") {
  if (props.customerLockedReason) {
    emit("customerLocked", props.customerLockedReason);
    return;
  }
  customerSeed.value = typeof seed === "string" ? seed : "";
  customerSheetOpen.value = true;
}
// Foco devolvido ao CONTEXTO quando o modal fecha: o diálogo é controlado (sem
// trigger do reka), então sem isto o foco morria no body.
const customerChipRef = ref<{ $el?: HTMLElement } | null>(null);
watch(customerSheetOpen, async (open) => {
  if (open || !import.meta.client) return;
  await nextTick();
  customerChipRef.value?.$el?.focus();
  emit("customerClosed");
});

// Quem encolhe na barra estreita é o NOME do cliente, que corta com reticências e
// tem o nome inteiro no `title`. O rótulo ("Cliente", "Identificar cliente") não corta:
// com ele o chip guarda a largura inteira, e o padding nunca some (#3350).
const customerShown = computed(() => Boolean(props.customerName || props.customerLookup?.ref));
// O nome em duas partes (#5518): abaixo de 26rem (1024 px com a barra lateral aberta, 23,5rem)
// não cabe "Maria Santos" nem com os chips só em ícone, e a barra mostra o primeiro nome inteiro;
// o resto continua no `title`, no leitor de tela e no texto do chip, só fora da vista.
const customerChipName = computed(() => {
  const full = (props.customerName || props.customerLookup?.email || props.customerLookup?.tax_id || props.customerLookup?.ref || "").trim();
  const space = full.search(/\s/);
  return space < 0 ? { full, first: full, rest: "" } : { full, first: full.slice(0, space), rest: full.slice(space) };
});

const confirmClear = ref(false);
function runClear() {
  confirmClear.value = false;
  emit("clear");
}
/** A porta "Liberar comanda" da barra de contexto pede a MESMA confirmação de sempre. */
function askRelease() {
  if (!props.hasOpenTab || props.readOnly) return;
  confirmClear.value = true;
}
defineExpose({ openCustomer: openCustomerSheet, askRelease });
</script>

<template>
  <div class="flex min-w-0 flex-nowrap items-center gap-2">
    <!-- MODO DE ATENDIMENTO (v4): o seletor da suíte, o ligado `solid` (o ativo único
         da suíte), com ícone que dobra a leitura e `aria-pressed` para o leitor de tela. -->
    <div v-if="!readOnly && !hideSalesModes" class="inline-flex shrink-0 items-center gap-1 max-lg:hidden" role="group" aria-label="Modo de atendimento" data-pos-sales-modes>
      <NuxtButton
        v-for="mode in SALES_MODES"
        :key="mode.ref"
        :size="controlSize"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        :active="(salesMode || 'counter') === mode.ref"
        :icon="mode.icon"
        :aria-pressed="(salesMode || 'counter') === mode.ref"
        :data-pos-sales-mode-active="(salesMode || 'counter') === mode.ref ? '' : undefined"
        :disabled="loading"
        @click="$emit('salesModeChange', mode.ref)"
      >
        <span class="sr-only">{{ mode.label }}</span>
        <span class="hidden @min-[60rem]:inline" aria-hidden="true">{{ mode.label }}</span>
      </NuxtButton>
    </div>
    <!-- tab number (renameable) -->
    <template v-if="hideTitle" />
    <div v-else-if="renaming" class="relative flex items-center gap-1" data-pos-tab-rename>
      <!-- As mesas do Salão (vínculo OPCIONAL): um toque dá o nome e liga a mesa.
           Quem prefere escrever escreve; balcão segue sem mesa. -->
      <div
        v-if="seatingSpots?.length"
        class="absolute top-full left-0 z-40 mt-1 grid w-[min(22rem,80vw)] gap-2 rounded-lg border border-border bg-popover p-2.5 text-popover-foreground shadow-lg"
        data-pos-tab-rename-spots
      >
        <p class="op-micro text-muted-foreground">Ou escolha a mesa do salão</p>
        <div class="flex max-h-48 flex-wrap gap-1.5 overflow-y-auto">
          <NuxtButton
            v-for="spot in seatingSpots"
            :key="spot.ref"
            :size="controlSize"
            color="neutral"
            variant="outline"
            active-color="primary"
            active-variant="solid"
            :active="spot.ref === seatingSpotRef"
            :disabled="occupied.has(spot.ref) && spot.ref !== seatingSpotRef"
            :title="occupied.has(spot.ref) && spot.ref !== seatingSpotRef ? `${spot.label} já tem comanda aberta` : spot.area"
            :data-pos-spot-option="spot.ref"
            :label="spot.label"
            @mousedown.prevent
            @click="pickSpot(spot)"
          />
        </div>
        <NuxtButton
          v-if="seatingSpotRef"
          color="primary"
          variant="ghost"
          class="justify-self-start"
          label="Tirar a mesa desta comanda"
          @mousedown.prevent
          @click="clearSpot"
        />
      </div>
      <UiInput
        :model-value="renameValue"
        class="h-10 w-40 text-lg font-semibold"
        placeholder="Mesa, nome…"
        :maxlength="tabMaxLength || 64"
        autofocus
        :aria-describedby="renameHint ? 'pos-tab-rename-hint' : undefined"
        @update:model-value="onRenameInput"
        @keydown="onRenameKeydown"
      />
      <NuxtButton color="neutral" variant="ghost" icon="i-lucide-check" square aria-label="Confirmar nome" @click="confirmRename" />
      <NuxtButton color="neutral" variant="ghost" icon="i-lucide-x" square aria-label="Cancelar" @click="cancelRename" />
      <p
        v-if="renameHint"
        id="pos-tab-rename-hint"
        role="alert"
        class="absolute left-0 top-full z-20 mt-1 w-max max-w-72 rounded-md bg-default px-2 py-1 text-xs text-error shadow-md ring ring-default"
        data-pos-tab-rename-hint
      >{{ renameHint }}</p>
    </div>
    <NuxtButton
      v-else-if="hasOpenTab && canRename && !readOnly"
      color="neutral"
      variant="ghost"
      class="max-w-56 shrink-0 font-normal"
      aria-label="Renomear comanda"
      title="Renomear comanda"
      data-pos-tab-title
      @click="startRename"
    >
      <span class="flex min-w-0 flex-col text-left leading-none">
        <h1 class="truncate py-0.5 op-heading tabular-nums" :title="title.title">{{ title.title }}</h1>
        <span v-if="title.ref || openedAt" class="mt-0.5 op-micro text-muted-foreground tnum lg:hidden" data-pos-tab-subtitle>{{ [title.ref, openedAt ? `aberta ${openedAt}` : ""].filter(Boolean).join(" · ") }}</span>
      </span>
      <span v-if="title.ref" class="shrink-0 self-end pb-1 op-micro text-muted-foreground tnum max-lg:hidden" data-pos-tab-number>{{ title.ref }}</span>
      <!-- O lápis é enfeite (o botão já diz "Renomear comanda"): some abaixo do `lg` e na
           barra sem teclas, abaixo de 50rem, o mesmo corte em que os chips largam o F6, F7
           e F8. A folga dele é a do nome do cliente: a 1024 px o chip Cliente guarda o
           padding inteiro (#3350) e a 1366 px "Maria Santos" cabe inteiro (#5486). -->
      <Icon name="lucide:pencil" class="size-3.5 shrink-0 text-muted-foreground max-lg:hidden @max-[50rem]:hidden" />
    </NuxtButton>
    <span v-else-if="hasOpenTab" class="inline-flex max-w-56 shrink-0 items-center gap-1.5 px-2" data-pos-tab-title>
      <span class="flex min-w-0 flex-col leading-none">
        <h1 class="truncate py-0.5 op-heading tabular-nums" :title="title.title">{{ title.title }}</h1>
        <span v-if="title.ref || openedAt" class="mt-0.5 op-micro text-muted-foreground tnum lg:hidden" data-pos-tab-subtitle>{{ [title.ref, openedAt ? `aberta ${openedAt}` : ""].filter(Boolean).join(" · ") }}</span>
      </span>
      <span v-if="title.ref" class="shrink-0 self-end pb-1 op-micro text-muted-foreground tnum max-lg:hidden" data-pos-tab-number>{{ title.ref }}</span>
    </span>
    <h1 v-else class="whitespace-nowrap px-2 op-heading">Venda rápida</h1>
    <NuxtBadge
      v-if="hasOpenTab && transferredFrom"
      color="neutral"
      class="shrink-0"
      :label="transferredFrom.label"
      :title="transferredFrom.title"
      :aria-label="transferredFrom.title"
      data-pos-tab-transferred-from
    />
    <!-- O traço também é enfeite (o espaço entre o título e os chips já separa): fica só
         na barra folgada, a partir de 50rem, e na apertada a folga vai para o nome (#5486). -->
    <div class="hidden h-6 w-px shrink-0 bg-border lg:@min-[50rem]:block" aria-hidden="true" data-pos-sale-bar-divider />

    <!-- OS TRÊS CHIPS CARREGAM A PRÓPRIA TECLA: F6 · F7 · F8, na ordem em que
         aparecem. O atalho existia e só vivia no dicionário (tecla `?`), que é
         onde se aprende, não onde se lembra. No balcão quem ensina é a tela: a
         tecla ao lado do botão é o que faz a mão largar o mouse.

         `aria-hidden` nos três: quem usa leitor de tela navega por foco, e o
         nome acessível do botão não deve virar "Identificar cliente F6". -->

    <!-- customer chip, e, na encomenda anônima, o CHAMADO.
         O checkout tinha um cartaz dizendo "identifique o cliente" a 400px de
         distância do único botão que faz isso. Dois lugares para uma pendência:
         um que fala e outro que resolve. Agora quem fala é o próprio botão:
         ele pulsa, ganha a cor do alerta e diz o porquê no `title`.
         `motion-safe:` porque pulso é enfeite para quem pediu para a tela parar
         de se mexer; a cor e a borda seguram o recado sozinhas. -->
    <NuxtButton
      ref="customerChipRef"
      data-context-entry="customer"
      :size="controlSize"
      :color="customerRequired ? 'primary' : 'neutral'"
      variant="outline"
      class="h-auto min-h-8 gap-2 py-1 @min-[36rem]:min-w-28"
      :class="[customerShown ? 'min-w-0 shrink' : 'shrink-0', customerRequired ? 'motion-safe:animate-pulse' : '']"
      :aria-haspopup="customerInline ? undefined : 'dialog'"
      :title="customerLockedReason || (customerRequired ? 'A encomenda precisa de cliente: é quem a casa avisa se algo mudar até a data' : 'Cliente (F6)')"
      @click="readOnly || customerInline ? $emit('openCustomer') : openCustomerSheet()"
    >
      <Icon
        :name="customerRequired ? 'lucide:user-round-plus' : 'lucide:user-round'"
        class="size-4 shrink-0"
        :class="customerRequired ? '' : 'text-muted-foreground'"
      />
      <span v-if="customerShown" class="min-w-0 max-w-44 truncate text-left leading-tight font-semibold max-sm:sr-only" :title="customerChipName.full">{{ customerChipName.first }}<span v-if="customerChipName.rest" class="@max-[26rem]:sr-only" data-pos-customer-name-rest>{{ customerChipName.rest }}</span></span>
      <span v-else class="whitespace-nowrap max-sm:sr-only" :class="customerRequired ? '' : 'text-muted-foreground'"><span class="hidden @min-[50rem]:inline">Identificar cliente</span><span class="@min-[50rem]:hidden">Cliente</span></span>
      <OperatorKbd
        v-if="!coarsePointer"
        class="hidden @min-[50rem]:inline-flex"
        aria-hidden="true"
      >F6</OperatorKbd>
    </NuxtButton>

    <!-- QUANDO: o segundo, logo depois do cliente, na ordem do funil da
         encomenda (decisão do dono, 19/11/2026, #2754: a data diz o que a casa
         pode prometer). A data morava dentro do formulário de ENTREGA, e por
         isso a retirada agendada não existia: a casa recebe encomenda por
         telefone e o balcão não tinha onde escrever isso. "Para hoje" é o
         padrão e é uma AFIRMAÇÃO, não um campo vazio; por isso a borda
         tracejada (v4) enquanto nada foi agendado. -->
    <!-- NO BALCÃO o "Agora F7" tracejado continua sendo a porta da encomenda:
         agendar troca o modo e abre a mesma pergunta (`pages/index.vue`,
         `leaveCounterThen`). O recebimento do balcão são os dois chips abaixo. -->
    <NuxtButton
      v-if="hasOpenTab"
      :size="controlSize"
      :color="scheduleConflict ? 'error' : (scheduled ? 'primary' : 'neutral')"
      variant="outline"
      class="min-w-0 shrink-0 gap-2 max-sm:hidden"
      :class="scheduleConflict || scheduled ? '' : 'text-muted-foreground'"
      data-context-entry="schedule"
      aria-haspopup="dialog"
      :aria-label="`Quando: ${isCounter ? 'Agora' : scheduleLabel}`"
      :title="scheduleConflictReason || (isCounter ? 'Agora. Quando (F7): agendar vira encomenda' : `${scheduleLabel}. Quando (F7)`)"
      @click="$emit('openSchedule')"
    >
      <Icon
        :name="scheduleConflict ? 'lucide:triangle-alert' : (scheduled ? 'lucide:calendar-clock' : 'lucide:clock')"
        class="size-4 shrink-0"
        :class="scheduleConflict ? '' : 'text-muted-foreground'"
      />
      <!-- "Agora" é curto e aparece a partir de 26rem. A data da encomenda ("Amanhã, a partir
           das 9h", 171 px no Linux) só a partir de 38rem: abaixo disso ela tirava do nome do
           cliente a largura dele ("Ma…" em 37 px a 1024 px com a barra lateral compacta, 33,5rem,
           #5518) e, abaixo de 33rem, empurrava a barra para além da borda. Sem o rótulo, a data
           segue no `title` e no nome acessível do chip. -->
      <span class="hidden whitespace-nowrap" :class="[isCounter ? '@min-[26rem]:inline' : '@min-[38rem]:inline', scheduled || scheduleConflict ? 'font-semibold' : '']" aria-hidden="true">{{ isCounter ? 'Agora' : scheduleLabel }}</span>
      <OperatorKbd
        v-if="!coarsePointer"
        class="hidden @min-[50rem]:inline-flex"
        aria-hidden="true"
      >F7</OperatorKbd>
    </NuxtButton>

    <!-- RECEBIMENTO: o terceiro irmão. Como o cliente, é fato do PEDIDO,
         decidido na abertura do atendimento e revisto de relance daqui em
         diante. Na barra ele é LEITURA com porta de saída; o lugar onde se
         decide é o começo do fluxo, não esta barra. -->
    <!-- BALCÃO: "Consumir aqui" e "Para levar" (#3193). Quem quer levar tinha só a
         porta da encomenda; agora é um toque, e a Cozinha lê no ticket se monta no
         prato ou embala. F8 troca entre os dois. O ligado é o `solid` da suíte, o
         mesmo do seletor Balcão/Encomendas: no `soft` o desligado lia mais forte. -->
    <div
      v-if="hasOpenTab && isCounter"
      class="inline-flex shrink-0 items-center gap-1 max-sm:hidden"
      role="group"
      aria-label="Consumir aqui ou levar (F8)"
      data-context-entry="service"
    >
      <NuxtButton
        v-for="service in COUNTER_SERVICES"
        :key="service.ref"
        :size="controlSize"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        class="min-w-0 gap-2"
        :class="currentService === service.ref ? '' : 'hidden @min-[50rem]:inline-flex'"
        :active="currentService === service.ref"
        :aria-pressed="currentService === service.ref"
        :data-pos-counter-service-active="currentService === service.ref ? '' : undefined"
        :title="currentService === service.ref ? `${service.label}. Toque para trocar (F8)` : service.label"
        :disabled="loading"
        @click="$emit('counterServiceChange', currentService === service.ref ? otherService : service.ref)"
      >
        <Icon :name="service.icon" class="size-4 shrink-0" />
        <span class="sr-only">{{ service.label }}</span>
        <!-- A barra estreita (abaixo de 50rem, onde as teclas somem dos outros chips)
             tem UM chip, o do estado atual, e tocar nele troca, como o F8: o mesmo
             lugar e o mesmo corte do chip antigo, que dizia o nome a partir de 36rem
             (no PDV de balcão, 1366 px, o operador lê "Para levar", não só o ícone).
             A partir de 50rem os dois aparecem; o desligado diz o nome a partir de
             72rem. Com os dois e os nomes à vista, o cliente do lado cortava em 1280
             e 1366 px (trava de geometria). -->
        <span
          class="hidden whitespace-nowrap"
          :class="currentService === service.ref ? '@min-[36rem]:inline' : '@min-[72rem]:inline'"
          aria-hidden="true"
        >{{ service.label }}</span>
      </NuxtButton>
      <!-- A tecla só aparece com a barra folgada (o mesmo corte dos dois nomes): em
           1280 px ela empurrava o cliente para as reticências. O F8 segue no nome do
           grupo e no dicionário de teclas. -->
      <OperatorKbd
        v-if="!coarsePointer"
        class="hidden @min-[72rem]:inline-flex"
        aria-hidden="true"
      >F8</OperatorKbd>
    </div>
    <NuxtButton
      v-if="hasOpenTab && !isCounter"
      :size="controlSize"
      :color="fulfillmentType === 'delivery' ? 'primary' : 'neutral'"
      variant="outline"
      class="min-w-0 shrink-0 gap-2 max-sm:hidden"
      aria-haspopup="dialog"
      :aria-label="`Recebimento: ${fulfillmentLabel}`"
      :title="`${fulfillmentLabel}. Recebimento (F8)`"
      data-context-entry="fulfillment"
      @click="$emit('openFulfillment')"
    >
      <Icon :name="fulfillmentType === 'delivery' ? 'lucide:bike' : 'lucide:store'" class="size-4 shrink-0 text-muted-foreground" />
      <!-- O rótulo ("Entrega · Centro") a partir de 44rem, onde cabe com a data e o nome
           inteiro (1366 px com a barra lateral aberta: 44,9rem). Abaixo disso ele empurrava a
           barra para além da borda (1280 px com a barra lateral aberta, 39,5rem: "Entrega · Centr"
           cortado sem reticências) e deixava o nome do cliente em 68 px (#5518). O ícone segue
           dizendo entrega ou retirada; o rótulo inteiro, no `title` e no nome acessível. -->
      <span class="hidden whitespace-nowrap font-semibold @min-[44rem]:inline" aria-hidden="true">{{ fulfillmentLabel }}</span>
      <OperatorKbd
        v-if="!coarsePointer"
        class="hidden @min-[50rem]:inline-flex"
        aria-hidden="true"
      >F8</OperatorKbd>
    </NuxtButton>

    <!-- Liberar comanda: a porta mora no fim da barra de contexto (`pages/index.vue`,
         v4); o gesto e a confirmação continuam aqui (`askRelease`). -->
    <PosCustomerModal
      v-model:open="customerSheetOpen"
      :seed-query="customerSeed"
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
      :customer-decision="readOnly || customerInline ? null : customerDecision"
      :customer-merge-busy="customerMergeBusy"
      :customer-release-busy="customerReleaseBusy"
      @update:customer-name="$emit('update:customerName', $event)"
      @update:customer-phone="$emit('update:customerPhone', $event)"
      @update:customer-tax-id="$emit('update:customerTaxId', $event)"
      @update:customer-email="$emit('update:customerEmail', $event)"
      @search="$emit('search', $event)"
      @select-result="$emit('selectResult', $event)"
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

    <NuxtModal
      :open="confirmClear"
      title="Liberar comanda?"
      :description="hasFiredItems
        ? 'Isso descarta este atendimento e libera a comanda. O que já foi enviado à cozinha é cancelado: avise quem está lá dentro. Não dá para desfazer.'
        : 'Isso descarta este atendimento e libera a comanda. A ação não pode ser desfeita.'"
      :ui="{ content: 'sm:max-w-sm' }"
      data-pos-release-tab
      @update:open="(value: boolean) => { if (!value) confirmClear = false; }"
    >
      <template #footer>
        <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <NuxtButton color="neutral" variant="outline" label="Cancelar" @click="confirmClear = false" />
          <NuxtButton color="error" label="Liberar comanda" :disabled="loading" @click="runClear" />
        </div>
      </template>
    </NuxtModal>
  </div>
</template>
