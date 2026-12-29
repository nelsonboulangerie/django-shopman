<script setup lang="ts">
import { cartBatchFloor, cartHoldBanner, cartReservationNotice, holdBannerVariant, holdCountdown, isOptimisticLine, lineHoldState, linePrice, reservationDeadlineMs } from '~/presentation/cart'
import { cartLinePromise, cartReadyLine } from '~/presentation/promise'
import { dietaryNotices } from '~/presentation/menu'
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
import { cartDayItemLine, cartDayReadyLine, shortDayLabel } from '~/presentation/menuDay'
import { metaForCartLine } from '~/composables/useCartState'
import type { CartItemProjection } from '~/types/shopman'
import { formatCount } from '~/utils/display'

const { outcome: reorderOutcome } = useReorder()
const {
  cart,
  rateLimitRecovery,
  hasPendingMutations,
  clockOffsetMs,
  setSkuQty,
  setLineQty,
  refreshCart
} = useCartState()

const checkoutAction = computed(() => cart.value.actions.find(action => action.ref === 'checkout') || null)
const continueAction = computed(() => cart.value.actions.find(action => action.ref === 'continue_shopping') || null)
const checkoutTarget = computed(() => checkoutAction.value?.href || '/finalizar')
const checkoutDisabled = computed(() => !checkoutAction.value?.enabled)
const checkoutReason = computed(() => checkoutAction.value?.reason || '')
// O cartão do total só flutua enquanto deixa a página à vista (#3573): com a fonte do
// sistema a 200 % ele desce para o fim do conteúdo.
const actionDock = ref<HTMLElement | null>(null)
const actionDockFloats = useActionDockFit(actionDock)
// EXPERIMENT(duvida-no-ponto) remove_after 2027-02-20
const duvidaNoPonto = useExperience('duvida-no-ponto')

// Timeout transparente: deadline explícito + countdown vivo enquanto há
// itens planejados; o estado é re-sincronizado a cada 30s (materialização
// chega pelo servidor).
const holdBanner = computed(() => cartHoldBanner(cart.value))
const nowMs = ref(0)
let clockTimer: ReturnType<typeof setInterval> | null = null
let holdPollTimer: ReturnType<typeof setInterval> | null = null
// Todo prazo desta tela é contado pelo relógio do servidor (P2-07): o do aparelho
// pode estar errado, e a contagem derrapava com ele. 0 enquanto a tela não tem
// relógio (antes de montar).
const serverNowMs = computed(() => nowMs.value ? nowMs.value + clockOffsetMs.value : 0)
const bannerCountdown = computed(() => holdBanner.value?.kind === 'ready'
  ? holdCountdown(holdBanner.value.deadlineIso, serverNowMs.value)
  : null)

// Reserva com prazo à vista (WP-L11): "Guardamos seus itens até 19h18." Quando o
// prazo passa com a cliente na tela, a sacola é relida uma vez; as linhas dizem o
// que continua disponível, e a frase conta o que houve até o próximo gesto (que
// reserva de novo e traz a hora nova).
const lapsedReservationDisplay = ref<string | null>(null)
const reservationNotice = computed(() => cartReservationNotice(
  cart.value,
  serverNowMs.value,
  lapsedReservationDisplay.value,
  holdBanner.value?.kind === 'ready' ? holdBanner.value.deadlineIso : null
))
watch(() => reservationNotice.value?.kind, async (kind) => {
  if (kind === 'held') {
    lapsedReservationDisplay.value = null
    return
  }
  // Venceu agora, e a sacola na tela ainda é a de antes: guarda a hora e relê.
  if (kind !== 'lapsed' || reservationDeadlineMs(cart.value) === null) return
  lapsedReservationDisplay.value = cart.value.reserved_until_display
  if (!hasPendingMutations.value) await refreshCart().catch(() => null) // silêncio-deliberado: reconciliação passiva, a tela já mostra a hora que venceu
})
watch(() => cart.value.is_empty, (empty) => {
  if (empty) lapsedReservationDisplay.value = null
})

// Loja viva (#2785): o que muda na vitrine com a sacola aberta (a reserva de outra
// cliente venceu e o item voltou, o item esgotou, a fornada ficou pronta) chega às
// linhas e às sugestões sem esperar o próximo gesto. A recusa (409) já relê a sacola
// por conta própria.
useLiveStore(async () => {
  if (cart.value.is_empty || hasPendingMutations.value) return
  await refreshCart()
}, { causes: ['push', 'reopen', 'visible', 'poll'] })

onMounted(() => {
  // O shell global já trouxe a sacola e a página pode abrir imediatamente.
  // A reconciliação é passiva: atualiza a verdade sem manter a rota anterior
  // visível por vários segundos enquanto /cart/ responde.
  void refreshCart().catch(() => null) // silêncio-deliberado: reconciliação passiva, o shell já trouxe a sacola
  nowMs.value = Date.now()
  clockTimer = setInterval(() => { nowMs.value = Date.now() }, 1000)
  holdPollTimer = setInterval(() => {
    const hasHolds = cart.value.has_awaiting_confirmation_items || cart.value.has_ready_for_confirmation_items
    if (hasHolds && !hasPendingMutations.value) refreshCart().catch(() => null) // silêncio-deliberado: releitura periódica, a próxima volta tenta de novo
  }, 30_000)
})

onBeforeUnmount(() => {
  if (clockTimer) clearInterval(clockTimer)
  if (holdPollTimer) clearInterval(holdPollTimer)
})

// A data em que o pedido vai sair, enquanto o cliente não escolheu: o piso que
// o "Finalizar" pré-seleciona. A linha conta a espera pela mesma data que a
// revisão vai contar.
const orderDate = computed(() => cartBatchFloor(cart.value.items)?.date || '')

function holdFor (line: CartItemProjection) {
  return lineHoldState(line, orderDate.value)
}

// Para quando fica o pedido, dito uma vez no alto: com a casa fechada, o corte
// do dia ou um item de fornada, a cliente sabe o dia antes do checkout. A linha
// recém-adicionada, que ainda espera a resposta do servidor, não cala a frase
// das outras.
const readyLine = computed(() => cartReadyLine(cart.value.items.filter(line => !isOptimisticLine(line))))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// B (OC-33 B1, direção E2): a sacola de outro dia diz o dia UMA vez, como a etapa
// feita do checkout no topo ("Quando · qui, 26/11 · Editar"); o pedido diz "Tudo
// pronto a partir das 15h"; a linha do item só traz a hora quando ela difere da do
// pedido. "Editar" reabre a folha "Quando" no cardápio.
const { is: cartExperienceIs } = useExperience('cardapio-dia-primeiro')
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const datedItems = computed(() => cart.value.items.filter(line => !isOptimisticLine(line)))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayStep = computed(() => (
  cartExperienceIs('b') && !cart.value.is_empty && cart.value.day ? shortDayLabel(cart.value.day.date) : ''
))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayReady = computed(() => (dayStep.value ? cartDayReadyLine(cart.value.day, datedItems.value) : ''))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
function linePromise (line: CartItemProjection): string {
  return dayStep.value ? cartDayItemLine(cart.value.day, datedItems.value, line) : cartLinePromise(line.promise)
}

// Lixeira e "Usar N disponíveis" mostram que estão em andamento até a sacola
// responder; a trava é por linha (remover A não trava B). A chave é a `line_id`:
// com escolhas, o mesmo SKU pode estar em duas linhas.
const { run: removeLine, isPending: removingLine } = usePendingAction(removeLineNow, { key: line => line.line_id })
const { run: adjustToAvailable, isPending: adjustingLine } = usePendingAction(adjustToAvailableNow, { key: line => line.line_id })

async function removeLineNow (line: CartItemProjection) {
  const meta = metaForCartLine(line)
  const prevQty = line.qty
  const hadOptions = !!line.has_options
  await setLineQty(line, 0)
  if (!import.meta.client) return
  // Desfazer: re-adiciona a quantidade anterior (toque acidental é recuperável).
  // A linha com escolhas não volta pelo SKU (sairia sem as escolhas): o aviso
  // fica sem o Desfazer, e o caminho é escolher de novo no cardápio.
  if (hadOptions) {
    useSonner(`${line.name} removido`)
    return
  }
  useSonner(`${line.name} removido`, {
    action: { label: 'Desfazer', onClick: () => { void setSkuQty(meta, prevQty) } }
  })
}

// Linha indisponível com algum estoque: ajusta para a quantidade disponível,
// em vez de só permitir remover (consistente com o fluxo de erro 409).
async function adjustToAvailableNow (line: CartItemProjection) {
  if (line.available_qty && line.available_qty > 0) {
    await setLineQty(line, line.available_qty)
  }
}

// Teto de estoque transparente: quando a linha já está no limite disponível, o
// "+" desabilita — mas não em silêncio. Mostramos quanto temos hoje, para o
// cliente entender o porquê (e, se faltar, os substitutos aparecem no 409).
function availabilityCeiling (line: CartItemProjection): number | null {
  if (!line.is_available || line.available_qty == null) return null
  return line.qty >= line.available_qty ? line.available_qty : null
}

useSeoMeta({
  title: 'Sacola'
})
</script>

<template>
  <main class="shop-section shop-dock-reserve pt-0 md:pb-0">
    <div class="shop-breadcrumb-bar mb-4">
      <div class="shop-container py-2">
        <UiBreadcrumbs
          :items="[
            { label: 'Início', link: '/' },
            { label: 'Sacola' }
          ]"
        />
      </div>
    </div>
    <div class="shop-container shop-stack-block">
      <section v-if="reorderOutcome && (reorderOutcome.skipped.length || !reorderOutcome.ok)" role="status" class="rounded-lg border p-4 shop-stack-tight">
        <h2 class="shop-title">{{ reorderOutcome.ok ? 'Pedido parcialmente adicionado' : 'Nenhum item foi adicionado' }}</h2>
        <p v-if="reorderOutcome.added.length">Adicionados: {{ reorderOutcome.added.map(item => item.name).join(', ') }}.</p>
        <p v-if="reorderOutcome.skipped.length">Ficaram de fora: {{ reorderOutcome.skipped.join(', ') }}. Não estão disponíveis agora.</p>
        <UiButton to="/menu" variant="outline">Escolher outros itens</UiButton>
        <UiButton variant="ghost" @click="reorderOutcome = null">Entendi</UiButton>
      </section>

      <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
      <div v-if="dayStep" class="-mt-4" data-cart-day-line>
        <CheckoutProgressSection title="Quando" state="done" icon="lucide:clock" @edit="navigateTo('/menu?trocar=1')">
          <template #summary>
            <span class="text-xl font-semibold text-foreground" data-decisive="availability">{{ dayStep }}</span>
          </template>
        </CheckoutProgressSection>
      </div>

      <div>
        <h1 class="shop-title">Sua sacola</h1>
        <p v-if="!cart.is_empty" class="mt-2 shop-muted">
          {{ `${formatCount(cart.items_count, 'item', 'itens')} · ${cart.grand_total_display}` }}
        </p>
        <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
        <p v-if="!cart.is_empty && (dayStep ? dayReady : readyLine)" class="mt-1 flex items-start gap-2 shop-body" data-cart-ready-line>
          <Icon name="lucide:clock" class="mt-0.5 size-4 shrink-0" />
          {{ dayStep ? dayReady : readyLine }}
        </p>
        <!-- Até quando a sacola guarda os itens (WP-L11): no alto, junto de quando o
             pedido fica pronto, porque as duas respondem "quando". Mesmo texto de
             apoio da linha de cima, nas duas larguras; sem ela, ocupa o lugar
             sozinha. É a única linha de prazo da tela. -->
        <p
          v-if="reservationNotice"
          class="mt-1 flex items-start gap-2 shop-body"
          :role="reservationNotice.kind === 'lapsed' ? 'status' : undefined"
          :data-cart-reservation="reservationNotice.kind"
        >
          <!-- A sacola, e não outro relógio: a linha de cima já tem um ("fica pronto às…"),
               e dois relógios empilhados diziam a mesma coisa. Aqui o que se diz é o que
               está guardado (coordenação, 19/11/2026). -->
          <Icon :name="reservationNotice.kind === 'held' ? 'lucide:shopping-bag' : 'lucide:timer-off'" class="mt-0.5 size-4 shrink-0" data-cart-reservation-icon />
          {{ reservationNotice.text }}
        </p>
      </div>

      <template v-if="cart">
        <!-- Banner de estoque alterado: aviso no topo quando ≥1 item ficou
             indisponível, acima do tratamento por-item (substitutos no 409 +
             aviso em cada linha). Copy do registro (CART_UNAVAILABLE_BANNER). -->
        <UiAlert v-if="!cart.is_empty && cart.has_unavailable_items" variant="warning" data-cart-unavailable-banner>
          <UiAlertTitle>{{ cart.unavailable_banner || 'O estoque de alguns itens mudou. Veja as opções em cada item abaixo.' }}</UiAlertTitle>
        </UiAlert>

        <UiAlert v-if="rateLimitRecovery" variant="warning">
          <UiAlertTitle>Aguarde um instante</UiAlertTitle>
          <UiAlertDescription>{{ rateLimitRecovery.detail }}</UiAlertDescription>
        </UiAlert>

        <UiAlert v-if="holdBanner?.kind === 'ready'" :variant="holdBannerVariant(holdBanner) ?? undefined" icon="lucide:party-popper" data-cart-hold-banner>
          <UiAlertTitle>
            Tudo pronto! Confirme{{ holdBanner.deadlineDisplay ? ` até ${holdBanner.deadlineDisplay}` : '' }}
          </UiAlertTitle>
          <UiAlertDescription>
            <p v-if="bannerCountdown" class="tabular-nums" aria-live="polite">Tempo restante: {{ bannerCountdown.display }}</p>
            <UiButton
              :to="checkoutTarget"
              size="sm"
              class="mt-2"
              icon="lucide:clipboard-check"
              :disabled="checkoutDisabled"
            >
              {{ checkoutAction?.label || 'Finalizar pedido' }}
            </UiButton>
          </UiAlertDescription>
        </UiAlert>

        <!-- A sacola entre a loja e a conversa (OC-16): a pergunta "substituir ou
             manter", o que mudou na sacola que chegou e a sacola aberta no WhatsApp. -->
        <CartPassageNotices :cart="cart" />

        <UiEmpty v-if="cart.is_empty" class="border">
          <UiEmptyMedia variant="icon">
            <Icon name="lucide:shopping-bag" />
          </UiEmptyMedia>
          <UiEmptyHeader>
            <UiEmptyTitle>{{ cart.empty_title }}</UiEmptyTitle>
            <UiEmptyDescription v-if="cart.empty_message">{{ cart.empty_message }}</UiEmptyDescription>
          </UiEmptyHeader>
          <UiEmptyContent class="flex flex-col items-center gap-2">
            <UiButton :to="continueAction?.href || '/menu'" icon="lucide:utensils">
              {{ continueAction?.label || 'Ver cardápio' }}
            </UiButton>
          </UiEmptyContent>
        </UiEmpty>

        <div v-else class="grid grid-cols-1 gap-x-10 gap-y-5 lg:grid-cols-[minmax(0,1fr)_360px]">
          <section class="min-w-0">
            <UiAlert v-if="checkoutDisabled && checkoutReason" variant="warning" class="mb-4">
              <UiAlertTitle>Antes de finalizar</UiAlertTitle>
              <UiAlertDescription>{{ checkoutReason }}</UiAlertDescription>
            </UiAlert>

            <div class="border-t">
              <div
                v-for="line in cart.items"
                :key="line.line_id"
                class="flex flex-wrap gap-3 border-b py-3"
                data-cart-line-item
              >
                <!-- A coluna do item tem piso de 10rem (ou a largura toda, se menor), que cresce com a fonte: com a fonte do
                     sistema a 200 % a foto deixava 100 px para nome, preço e quantidade, e o
                     seletor saía da tela (X11, OC-30). Aí a coluna desce para baixo da foto. -->
                <div class="size-24 shrink-0 self-start drop-shadow-sm transition-transform duration-200 hover:-rotate-1 motion-reduce:hover:rotate-0">
                  <div class="shop-photo-frame shop-photo-frame-sm size-full">
                    <div class="shop-photo-mat-sm size-full overflow-hidden bg-muted">
                      <img
                        v-if="line.image_url"
                        :src="line.image_url"
                        :alt="line.name"
                        loading="lazy"
                        decoding="async"
                        class="size-full object-cover"
                        :class="!line.is_available && !holdFor(line) ? 'shop-photo-unavailable' : ''"
                      >
                      <div v-else class="flex size-full items-center justify-center text-muted-foreground" :class="!line.is_available && !holdFor(line) ? 'opacity-60' : ''">
                        <Icon name="lucide:croissant" class="size-5" />
                      </div>
                    </div>
                  </div>
                </div>

                <div class="min-w-[min(10rem,100%)] flex-1 basis-0">
                  <div class="flex items-start gap-2">
                    <h3 class="shop-item-title line-clamp-2 min-w-0 flex-1">{{ line.name }}</h3>
                    <UiButton
                      variant="ghost"
                      size="icon"
                      icon="lucide:trash-2"
                      class="-my-3 -mr-3 size-11 shrink-0 text-muted-foreground hover:text-destructive"
                      data-cart-remove-line
                      :aria-label="`Remover ${line.name}`"
                      :loading="removingLine(line.line_id)"
                      @click="removeLine(line)"
                    />
                  </div>
                  <!-- O unitário que a cliente paga; com promoção do produto, o
                       cheio vem riscado depois, com "antes" (como no cardápio). -->
                  <p class="mt-0.5 shop-meta" data-cart-line-price data-decisive="price">
                    {{ line.qty }} ×
                    <template v-if="linePrice(line).original">
                      <span class="font-semibold text-foreground">{{ linePrice(line).current }}</span>
                      cada, antes <span class="line-through">{{ linePrice(line).original }}</span>
                    </template>
                    <template v-else>{{ linePrice(line).current }} cada</template>
                  </p>
                  <p v-if="line.discount_label" class="mt-0.5 text-sm font-semibold text-promotion" data-decisive="price">{{ line.discount_label }}</p>
                  <p v-if="line.availability_warning && !holdFor(line)" class="mt-0.5 text-sm text-destructive" data-decisive="availability">{{ line.availability_warning }}</p>

                  <!-- Preparado na hora: promessa DECLARADA da casa (finalizado no
                       momento de servir). Eixo próprio — o croque da vitrine tem o
                       selo, e o croque que espera a fornada de amanhã tem o selo E
                       a espera logo abaixo: um diz o que É, a outra diz quando vem. -->
                  <div v-if="line.is_made_to_order && line.made_to_order_label" class="mt-2" data-cart-line-made-to-order>
                    <UiBadge variant="outline">
                      <Icon name="lucide:chef-hat" class="mr-1 size-3.5" />
                      {{ line.made_to_order_label }}
                    </UiBadge>
                  </div>

                  <!-- Quando ESTE item fica pronto: a mesma frase do card e do
                       produto, escrita pelo servidor. Só a de fornada aparece na
                       linha; pronto agora é o normal, e casa fechada é dito uma
                       vez no alto da sacola. -->
                  <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
                  <p v-if="linePromise(line)" class="mt-2 flex items-start gap-1 shop-meta text-foreground" data-cart-line-promise data-decisive="availability">
                    <Icon name="lucide:clock" class="mt-px size-3.5 shrink-0" />
                    {{ linePromise(line) }}
                  </p>

                  <template v-if="holdFor(line)">
                    <!-- A fila só aparece na linha em espera SEM promessa: com dia e
                         hora garantidos a linha já diz quando, e "Lista de espera"
                         ao lado de data marcada são dois fatos para o mesmo item
                         (DEV-2026-1235). Quem decide é o servidor (`waitlist_notice`);
                         o aviso de prioridade é decisão do dono de 14/07/2026
                         (registro omotenashi, CART_WAITLIST_NOTICE). -->
                    <div v-if="holdFor(line)!.kind === 'awaiting' && line.waitlist_notice" class="mt-2" data-cart-line-awaiting>
                      <UiBadge variant="outline" class="mb-1">
                        <Icon name="lucide:clock" class="mr-1 size-3.5" />
                        Lista de espera
                      </UiBadge>
                      <p class="shop-meta">{{ line.waitlist_notice }}</p>
                    </div>
                    <div v-else-if="holdFor(line)!.kind === 'ready'" class="mt-2" data-cart-line-ready>
                      <UiBadge variant="default">
                        <Icon name="lucide:party-popper" class="mr-1 size-3.5" />
                        Confirme{{ holdFor(line)!.deadlineDisplay ? ` até ${holdFor(line)!.deadlineDisplay}` : '' }}
                      </UiBadge>
                    </div>
                  </template>

                  <div class="mt-2 flex flex-wrap items-center justify-between gap-3">
                    <QuantityControl
                      :meta="metaForCartLine(line)"
                      :line="line"
                      :qty="line.qty"
                      :disabled="!line.is_available"
                      :max-qty="line.available_qty"
                      :min-qty="1"
                      compact
                    />
                    <UiButton
                      v-if="!line.is_available && !holdFor(line) && line.available_qty && line.available_qty > 0"
                      size="sm"
                      variant="outline"
                      :loading="adjustingLine(line.line_id)"
                      @click="adjustToAvailable(line)"
                    >
                      Usar {{ line.available_qty }} disponíve{{ line.available_qty > 1 ? 'is' : 'l' }}
                    </UiButton>
                    <!-- Sem sobra nenhuma, "Usar N" não existe e a linha ficava sem
                         saída: aviso vermelho e a lixeira. O sino é o caminho de
                         volta — e só aparece na falta honesta, nunca na pausa. -->
                    <StockNotifyButton
                      v-if="line.is_notifiable && !holdFor(line)"
                      :sku="line.sku"
                      :name="line.name"
                      :subscribed="line.is_notify_subscribed"
                      compact
                    />
                    <CartLineTotal :line="line" stacked class="ml-auto" :class="cart.summary_pending ? 'opacity-60' : ''" />
                  </div>
                  <p
                    v-if="availabilityCeiling(line) !== null"
                    class="mt-1 flex items-center gap-1 shop-meta"
                    aria-live="polite"
                    data-cart-line-ceiling
                    data-decisive="availability"
                  >
                    <Icon name="lucide:info" class="size-3.5 shrink-0" />
                    Por hoje, temos {{ formatCount(availabilityCeiling(line)!, 'unidade', 'unidades') }} deste item.
                  </p>
                  <DietaryWarningBadges :warnings="dietaryNotices(line)" class="mt-2" data-cart-line-dietary />
                  <!-- Observação DESTE item para a cozinha (meta.notes da linha).
                       A do pedido inteiro continua na finalização. -->
                  <CartLineNote :line="line" />
                </div>
              </div>
            </div>

            <CartUpsellRail v-if="cart.upsell" :upsell="cart.upsell" heading="Que tal adicionar?" class="mt-4" />

            <!-- No celular o resumo não tem botões (o dock leva ao checkout), então o
                 caminho de volta ao cardápio mora aqui. No computador ele já está no
                 resumo, ao lado: duas vezes na mesma tela é repetição. -->
            <UiButton
              to="/menu"
              variant="ghost"
              icon="lucide:arrow-left"
              class="mt-4 w-full justify-center text-muted-foreground md:hidden"
              data-cart-continue-mobile
            >
              Continuar comprando
            </UiButton>

            <div v-if="cart.minimum_order_progress" class="mt-4 border-b pb-4">
              <p class="mb-2 shop-body">
                <span class="text-muted-foreground">{{ cart.minimum_order_progress.warning_prefix || 'Faltam' }}</span>
                <span class="font-semibold tabular-nums"> {{ cart.minimum_order_progress.remaining_display }} </span>
                <span class="text-muted-foreground">{{ cart.minimum_order_progress.warning_middle || 'para o pedido mínimo de' }}</span>
                <span class="font-semibold tabular-nums"> {{ cart.minimum_order_progress.minimum_display }}</span>
              </p>
              <UiProgress :model-value="cart.minimum_order_progress.percent" />
              <UiButton to="/menu" variant="outline" size="sm" icon="lucide:plus" class="mt-3 w-full">
                {{ cart.minimum_order_progress.add_more_cta || 'Adicionar mais itens' }}
              </UiButton>
            </div>

            <div v-if="cart.free_delivery_progress" class="mt-4 border-b pb-4" data-cart-free-delivery>
              <div class="mb-2 flex items-center justify-between gap-3 shop-body">
                <span class="flex items-center gap-2">
                  <Icon name="lucide:truck" class="size-4" />
                  Faltam <strong class="tabular-nums">{{ cart.free_delivery_progress.remaining_display }}</strong> para frete grátis
                </span>
              </div>
              <UiProgress :model-value="cart.free_delivery_progress.percent" />
            </div>

            <UiAlert v-if="cart.delivery_zone_error" variant="destructive" class="mt-4">
              <UiAlertTitle>Endereço fora da área de entrega</UiAlertTitle>
              <UiAlertDescription>Escolha a retirada na loja ou um endereço dentro da nossa área.</UiAlertDescription>
            </UiAlert>

            <CartContinueInConversation :cart="cart" />

          </section>

          <aside class="min-w-0 lg:sticky lg:top-24 lg:self-start">
            <h2 class="shop-heading">Resumo</h2>
            <div class="mt-2" :class="cart.summary_pending ? 'opacity-60 transition-opacity' : 'transition-opacity'">
              <CartSummaryBreakdown :cart="cart" flat />
            </div>
            <div class="mt-4 hidden flex-col gap-2 md:flex">
              <UiButton
                :to="checkoutTarget"
                class="w-full"
                size="lg"
                icon="lucide:clipboard-check"
                :disabled="checkoutDisabled"
              >
                {{ checkoutAction?.label || 'Finalizar pedido' }}
              </UiButton>
              <p v-if="checkoutDisabled && checkoutReason" class="text-center shop-meta" data-decisive="state">
                {{ checkoutReason }}
              </p>
              <UiButton
                v-if="continueAction"
                :to="continueAction.href"
                variant="outline"
                class="w-full"
              >
                {{ continueAction.label }}
              </UiButton>
            </div>
            <!-- EXPERIMENT(duvida-no-ponto) remove_after 2027-02-20 -->
            <FaqAtPoint v-if="duvidaNoPonto.is('b')" point="cart" class="mt-6" />
          </aside>
        </div>
      </template>

      <div
        v-if="!cart.is_empty"
        ref="actionDock"
        class="shop-action-dock shop-stack-tight rounded-lg border border-ink bg-ink p-3 text-ink-foreground shadow-lg md:hidden"
        :class="{ 'shop-action-dock--in-flow': !actionDockFloats }"
        :data-focus-obstruction="actionDockFloats ? '' : undefined"
      >
        <div class="flex flex-wrap items-baseline justify-between gap-x-3">
          <p class="shop-body text-ink-foreground/80">Total do pedido</p>
          <p class="shop-price-strong" :class="cart.summary_pending ? 'opacity-70' : ''" data-decisive="total">{{ cart.grand_total_display }}</p>
        </div>
        <UiButton
          :to="checkoutTarget"
          size="lg"
          variant="default"
          icon="lucide:clipboard-check"
          class="w-full shop-action-inverted"
          :disabled="checkoutDisabled"
        >
          {{ checkoutAction?.label || 'Finalizar pedido' }}
        </UiButton>
        <p v-if="checkoutDisabled && checkoutReason" class="text-center text-sm text-ink-foreground/80" data-decisive="state">
          {{ checkoutReason }}
        </p>
      </div>
    </div>
  </main>
</template>
