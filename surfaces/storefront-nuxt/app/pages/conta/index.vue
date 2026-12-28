<script setup lang="ts">
import type { AccountSummary, ReorderConflictProjection } from '~/types/shopman'
import {
  accountGreeting,
  accountNavCards,
  isStepUpRequired,
  loyaltyView,
  orderOpenIcon,
  orderOpenLabel,
  ordersCountLabel,
  orderStatusAccentClass,
  orderStatusDotClass,
  reorderActionFrom
} from '~/presentation/account'
import { orderTrackingRoute } from '~/utils/routes'

definePageMeta({ middleware: 'account' })

const apiPath = useShopmanApiPath()
const session = useShopSession()
const { performAction, conflict, pending: reorderPending } = useReorder()
const requestHeaders = import.meta.server ? useRequestHeaders(['cookie']) : undefined

const { data: summary, pending } = await useFetch<AccountSummary>(apiPath('/api/v1/account/summary/'), {
  credentials: 'include',
  headers: requestHeaders,
  lazy: true
})
usePageContentPending(pending)

const greeting = computed(() => accountGreeting(
  summary.value?.customer_first_name || session.customerName.value,
  summary.value?.copy.greeting_prefix
))
const loyalty = computed(() => loyaltyView(summary.value?.loyalty))
const navCards = computed(() => accountNavCards(summary.value || null))
// Pedidos em andamento são o primeiro conteúdo da conta; o "Último pedido"
// vira fallback quando não há nada ativo (aí sim, repetir é o convite certo).
const activeOrders = computed(() => summary.value?.active_orders ?? [])
const countLabel = computed(() => ordersCountLabel(
  summary.value?.active_order_count || 0,
  summary.value?.total_order_count || 0
))
const lastOrder = computed(() => summary.value?.last_order || null)
// O "Último pedido" só aparece quando nada está em andamento: é pedido encerrado,
// e o botão dele diz "Ver pedido".
const LAST_ORDER_IS_OVER = { is_active: false } as const
const lastOrderReorder = computed(() => (lastOrder.value ? reorderActionFrom(lastOrder.value) : null))
const conflictRef = conflict as Ref<ReorderConflictProjection | null>
// Ação de substituição do diálogo de conflito (prefere a action 'replace'; senão a 1ª).
const conflictReplaceAction = computed(() => {
  const actions = conflictRef.value?.actions ?? []
  return actions.find(action => action.ref.includes('replace')) ?? actions[0] ?? null
})

const logoutOpen = ref(false)
const loggingOut = ref(false)

async function logout () {
  loggingOut.value = true
  try {
    const csrfHeaders = useShopmanCsrfHeaders()
    await $fetch(apiPath('/api/auth/logout/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include'
    })
    const farewell = summary.value?.copy.logout_farewell?.trim()
    if (import.meta.client && farewell) useSonner(farewell)
    session.reset()
    await navigateTo('/')
  } finally {
    loggingOut.value = false
    logoutOpen.value = false
  }
}

// "Não é você?" (D3d, #3451): quem herdou um número reciclado entra na conta da pessoa
// anterior. O gesto desliga o número desta conta e encerra a sessão; não tem desfazer pela
// loja, então a consequência vem antes do sim. Quem decide e desliga é o servidor (OC-07).
const notMeOpen = ref(false)
const notMeIssue = ref('')
const notMePending = ref(false)

// O servidor pede o código quando a sessão só conhece o número: ele chega a quem está com
// o número hoje. Confirmado, o gesto segue uma vez; recusado de novo, a caixa diz o motivo.
const notMeStepUpOpen = ref(false)
let notMeConfirmed = false

watch(notMeOpen, (open) => {
  if (!open) return
  notMeIssue.value = ''
  notMeConfirmed = false
})

async function onNotMeConfirmed () {
  notMeOpen.value = true
  await nextTick()
  notMeConfirmed = true
  await releaseNumber()
}

async function releaseNumber () {
  if (notMePending.value) return false
  notMePending.value = true
  try {
    return await sendNotMe()
  } finally {
    notMePending.value = false
  }
}

async function sendNotMe () {
  notMeIssue.value = ''
  let released = false
  try {
    const csrfHeaders = useShopmanCsrfHeaders()
    const response = await $fetch<{ released?: boolean }>(apiPath('/api/v1/account/not-me/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { confirm: true }
    })
    released = response?.released === true
  } catch (e) {
    if (!notMeConfirmed && isStepUpRequired(e)) {
      notMeOpen.value = false
      notMeStepUpOpen.value = true
      return false
    }
    notMeIssue.value = errorDetail(e, 'Não foi possível desligar o número agora. Tente de novo.')
    return false // a caixa fica aberta, com o motivo nela
  }
  // O servidor encerra a sessão nos dois casos; só `released: true` diz que o número saiu.
  session.reset()
  if (import.meta.client) {
    useSonner(released
      ? 'Pronto. Este número não abre mais esta conta.'
      : 'Você saiu da conta. Este número já não estava ligado a ela. Se ele abrir esta conta de novo, fale com a loja.')
  }
  await navigateTo('/')
}

// O aceite só faz sentido quando a ação oferecida de fato apaga a sacola.
const conflictNeedsAck = computed(() => !!conflictReplaceAction.value?.ref.includes('replace'))
const replaceAcknowledged = ref(false)
watch(conflictRef, () => { replaceAcknowledged.value = false })

function dismissConflict () {
  conflict.value = null
}

useSeoMeta({ title: () => summary.value?.copy.page_title || 'Minha Conta' })
</script>

<template>
  <main class="shop-section pt-0">
    <div class="shop-breadcrumb-bar mb-6">
      <div class="shop-container py-2">
        <UiBreadcrumbs :items="[{ label: 'Início', link: '/' }, { label: 'Conta' }]" />
      </div>
    </div>
    <div class="shop-container shop-stack-block">
      <!-- Sair mora no canto superior direito, na linha da saudação. Sem `flex-wrap`:
           com wrap, o flexbox quebra a linha assim que a contagem de pedidos cresce
           (a decisão é tomada no tamanho *máximo* do texto, antes de encolher), e o
           botão descia. Aqui a coluna da esquerda encolhe e o botão fica ancorado. -->
      <header class="flex items-start justify-between gap-3">
        <div class="min-w-0 flex-1">
          <!-- O h1 diz o que a página é; a saudação segue visível no mesmo lugar,
               mas não é o assunto da página (OC-32). -->
          <h1 class="sr-only">Sua conta</h1>
          <p class="truncate shop-title" data-account-greeting>{{ greeting }}</p>
          <p class="mt-0.5 shop-muted">
            <template v-if="pending">Carregando sua conta…</template>
            <template v-else>{{ countLabel }}</template>
          </p>
          <UiButton variant="link" size="sm" class="h-auto px-0" data-account-not-me @click="notMeOpen = true">
            Não é você?
          </UiButton>
        </div>
        <UiButton variant="ghost" size="sm" icon="lucide:log-out" class="shrink-0" @click="logoutOpen = true">Sair</UiButton>
      </header>

      <!-- Travessia de navegador: só aparece quando o browser embutido atrapalha uma pessoa
           já identificada. Acesso rápido fica opt-in em Segurança, não como convite no fluxo. -->
      <BrowserHandoffCard :identified="session.isAuthenticated.value" />

      <UiAlertDialog v-model:open="logoutOpen">
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>Sair da sua conta?</UiAlertDialogTitle>
            <UiAlertDialogDescription>
              Você precisará entrar de novo para ver seus pedidos e fidelidade. Seus dados ficam guardados.
            </UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <UiAlertDialogFooter>
            <UiAlertDialogCancel :disabled="loggingOut">Continuar na conta</UiAlertDialogCancel>
            <UiAlertDialogAction :disabled="loggingOut" @click.prevent="logout">
              {{ loggingOut ? 'Saindo…' : 'Sair' }}
            </UiAlertDialogAction>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>

      <UiAlertDialog v-model:open="notMeOpen">
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>Esta conta não é sua?</UiAlertDialogTitle>
            <UiAlertDialogDescription>
              Este número deixa de abrir esta conta e você sai dela. Na próxima entrada com ele, começa uma conta nova.
            </UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <UiAlert v-if="notMeIssue" variant="destructive">
            <UiAlertTitle>Não foi possível desligar</UiAlertTitle>
            <UiAlertDescription>{{ notMeIssue }}</UiAlertDescription>
          </UiAlert>
          <UiAlertDialogFooter>
            <UiAlertDialogCancel :disabled="notMePending">Continuar na conta</UiAlertDialogCancel>
            <UiAlertDialogAction data-not-me-confirm :disabled="notMePending" @click="releaseNumber">Não é minha, sair</UiAlertDialogAction>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>
      <AccountStepUpDialog
        v-model:open="notMeStepUpOpen"
        purpose="not_me"
        title="Confirme que o número é seu"
        description="Para desligar o número desta conta, confirme com o código que enviamos."
        @confirmed="onNotMeConfirmed"
      />

      <!-- Pedidos em andamento: quando existem, são a razão de abrir a Conta —
           vêm antes de tudo, inclusive da fidelidade. -->
      <section v-if="activeOrders.length" class="space-y-2" aria-labelledby="active-orders-heading">
        <div class="flex items-baseline justify-between gap-3">
          <h2 id="active-orders-heading" class="shop-kicker">
            {{ activeOrders.length === 1 ? 'Pedido em andamento' : 'Pedidos em andamento' }}
          </h2>
          <NuxtLink to="/conta/pedidos" class="shop-muted text-sm underline-offset-4 hover:underline">
            Ver todos
          </NuxtLink>
        </div>
        <ul class="space-y-2">
          <li
            v-for="order in activeOrders"
            :key="order.ref"
            class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-l-4 bg-card px-4 py-3"
            :class="orderStatusAccentClass(order.status_tone)"
          >
            <div class="min-w-0">
              <p class="flex items-center gap-2 font-semibold" data-decisive="state">
                <span class="size-2 shrink-0 rounded-full" :class="orderStatusDotClass(order.status_tone)" aria-hidden="true" />
                {{ order.status_label }}
                <span v-if="order.total_display" class="text-muted-foreground">· {{ order.total_display }}</span>
              </p>
              <p class="mt-0.5 truncate shop-muted">{{ order.ref }} · {{ order.created_at_display }}</p>
            </div>
            <UiButton :to="orderTrackingRoute(order.ref)" size="sm" icon="lucide:radar" class="shrink-0">
              Acompanhar
            </UiButton>
          </li>
        </ul>
      </section>

      <!-- Vitrine de fidelidade -->
      <section
        v-if="loyalty.available"
        class="overflow-hidden rounded-lg border bg-card"
        aria-labelledby="loyalty-heading"
      >
        <div class="flex flex-wrap items-end justify-between gap-4 border-b px-4 py-4">
          <div class="min-w-0">
            <p id="loyalty-heading" class="shop-kicker">
              {{ loyalty.tierDisplay || 'Programa de fidelidade' }}
            </p>
            <p class="mt-1 flex items-baseline gap-2">
              <span class="shop-price-strong">{{ loyalty.pointsBalance }}</span>
              <span class="shop-muted">pontos</span>
            </p>
          </div>
          <!-- Brilho da fidelidade sempre dourado (brass), nunca burgundy — nos dois temas. -->
          <Icon name="lucide:sparkles" class="size-7 shrink-0 text-brass" />
        </div>

        <div v-if="loyalty.hasStamps" class="shop-stack-block px-4 py-4">
          <div class="flex flex-wrap gap-2" role="img" :aria-label="`${loyalty.stampsCurrent} de ${loyalty.stampsTarget} selos`">
            <span
              v-for="slot in loyalty.slots"
              :key="slot.index"
              class="flex size-9 items-center justify-center rounded-full text-sm font-semibold transition-colors"
              :class="slot.filled
                ? 'bg-primary text-primary-foreground'
                : 'border-2 border-dashed border-muted-foreground/30 text-muted-foreground'"
            >
              <Icon v-if="slot.filled" name="lucide:check" class="size-4" />
              <span v-else class="tabular-nums">{{ slot.index }}</span>
            </span>
          </div>
          <p class="shop-body" :class="loyalty.cardComplete ? 'font-semibold text-primary' : 'text-muted-foreground'">
            {{ loyalty.stampsLabel }}
          </p>
        </div>
      </section>

      <!-- Último pedido: fallback quando nada está em andamento -->
      <section v-if="!activeOrders.length && lastOrder" class="space-y-2">
        <h2 class="shop-kicker">Último pedido</h2>
        <div class="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card px-4 py-3">
          <div class="min-w-0">
            <p class="font-semibold">{{ lastOrder.total_display }} · {{ lastOrder.status_label }}</p>
            <p class="shop-muted">{{ lastOrder.created_at_display }}</p>
          </div>
          <div class="flex shrink-0 gap-2">
            <UiButton :to="orderTrackingRoute(lastOrder.ref)" variant="outline" size="sm" :icon="orderOpenIcon(LAST_ORDER_IS_OVER)" data-order-open>{{ orderOpenLabel(LAST_ORDER_IS_OVER) }}</UiButton>
            <UiButton
              v-if="lastOrderReorder"
              size="sm"
              icon="lucide:rotate-ccw"
              :loading="!!reorderPending[lastOrder.ref]"
              @click="performAction(lastOrderReorder)"
            >
              {{ lastOrderReorder.label }}
            </UiButton>
          </div>
        </div>
      </section>

      <!-- Cartões de navegação -->
      <nav class="grid grid-cols-1 gap-3 sm:grid-cols-2" aria-label="Seções da conta">
        <NuxtLink
          v-for="card in navCards"
          :key="card.to"
          :to="card.to"
          class="group flex items-center gap-4 rounded-lg border bg-card px-4 py-4 transition-colors hover:border-primary/40 hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span class="flex size-11 shrink-0 items-center justify-center rounded-lg bg-muted text-foreground">
            <Icon :name="card.icon" class="size-5" />
          </span>
          <span class="min-w-0 flex-1">
            <span class="flex items-center gap-2 font-semibold">
              {{ card.label }}
              <UiBadge v-if="card.count" variant="secondary" size="sm" class="tabular-nums">{{ card.count }}</UiBadge>
            </span>
            <span class="block truncate shop-muted">{{ card.description }}</span>
          </span>
          <Icon name="lucide:chevron-right" class="size-5 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
        </NuxtLink>
      </nav>

      <UiAlertDialog :open="!!conflictRef" @update:open="open => { if (!open) dismissConflict() }">
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>{{ conflictRef?.copy.title.title || 'Sacola já tem itens' }}</UiAlertDialogTitle>
            <UiAlertDialogDescription>{{ conflictRef?.copy.message.message || conflictRef?.detail }}</UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <!-- Substituir apaga a sacola que o cliente montou, e isso não se desfaz:
               a consequência é nomeada e o aceite é explícito. As duas chaves já
               existiam no registro e não chegavam à tela. -->
          <UiField v-if="conflictNeedsAck" orientation="horizontal">
            <UiFieldContent>
              <UiFieldLabel for="reorder-replace-ack">
                {{ conflictRef?.copy.replace_ack_label?.message || 'Entendo que os itens atuais serão removidos.' }}
              </UiFieldLabel>
              <UiFieldDescription>{{ conflictRef?.copy.replace_help?.message }}</UiFieldDescription>
            </UiFieldContent>
            <UiCheckbox id="reorder-replace-ack" v-model="replaceAcknowledged" />
          </UiField>
          <UiAlertDialogFooter>
            <UiAlertDialogCancel>{{ conflictRef?.copy.cancel_label?.title || 'Manter minha sacola' }}</UiAlertDialogCancel>
            <UiAlertDialogAction
              v-if="conflictReplaceAction"
              :disabled="conflictNeedsAck && !replaceAcknowledged"
              @click="performAction(conflictReplaceAction)"
            >
              {{ conflictReplaceAction.label }}
            </UiAlertDialogAction>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>
    </div>
  </main>
</template>
