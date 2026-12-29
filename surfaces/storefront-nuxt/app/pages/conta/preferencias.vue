<script setup lang="ts">
import type { AccountStockAlertSubscription, AccountSummary } from '~/types/shopman'

definePageMeta({ middleware: 'account' })

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const requestHeaders = import.meta.server ? useRequestHeaders(['cookie']) : undefined

const preferencePending = ref<Record<string, boolean>>({})
const stockAlertCancelTarget = ref<AccountStockAlertSubscription | null>(null)
const stockAlertConfirmTarget = ref<AccountStockAlertSubscription | null>(null)
const adultDeclared = ref(false)
const adultDeclarationError = ref('')
const { setStockNotifyState, clearStockNotifyState } = useStockNotifyTransientState()

const { data: summary, pending, refresh: refreshSummary } = await useFetch<AccountSummary>(apiPath('/api/v1/account/summary/'), {
  credentials: 'include',
  headers: requestHeaders,
  lazy: true
})
usePageContentPending(pending)

// "Ativo" com o WhatsApp desligado nas duas chaves seria promessa falsa: a lista diz que não chega.
const whatsappOff = computed(() => (summary.value?.notification_preferences || []).some(
  pref => pref.key === 'whatsapp' && !pref.enabled && pref.order_notifications_enabled === false
))

// As que ainda não mudam o cardápio ficam à parte, com a frase que diz isso: ninguém confia num aviso que não existe (#5958).
const foodGroups = computed(() => {
  const all = summary.value?.food_preferences || []
  return [
    { note: '', prefs: all.filter(pref => pref.changes_menu !== false) },
    { note: 'Ainda não mudam o cardápio. Guardamos para as próximas novidades.', prefs: all.filter(pref => pref.changes_menu === false) }
  ].filter(group => group.prefs.length)
})

async function toggleFood (pref: { key: string, is_active: boolean }) {
  preferencePending.value = { ...preferencePending.value, [pref.key]: true }
  try {
    await $fetch(apiPath('/api/v1/account/preferences/food/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { key: pref.key, enabled: !pref.is_active }
    })
    await refreshSummary()
  } catch {
    // Falha (rede/429): re-sincroniza o switch com o servidor e avisa.
    await refreshSummary()
    if (import.meta.client) useSonner.error('Não foi possível salvar sua preferência. Tente de novo.')
  } finally {
    preferencePending.value = omitKey(preferencePending.value, pref.key)
  }
}

const notificationKeys = useState<Record<string, string>>('notification-intentions', () => ({}))

type NotificationTopic = 'news' | 'order'

// Duas chaves por canal: uma não mexe na outra (dono, 29/12/2026).
async function setNotification (topic: NotificationTopic, channel: string, enabled: boolean) {
  const pendingKey = `${topic}:${channel}`
  if (preferencePending.value[pendingKey]) return
  const intent = `${pendingKey}:${enabled}`
  notificationKeys.value[intent] ||= newRemoteMutationKey('notification')
  preferencePending.value = { ...preferencePending.value, [pendingKey]: true }
  try {
    await $fetch(apiPath('/api/v1/account/preferences/notifications/'), {
      method: 'POST',
      headers: { ...(await csrfHeaders()), 'Idempotency-Key': notificationKeys.value[intent] },
      credentials: 'include',
      body: { channel, enabled, ...(topic === 'order' ? { topic } : {}) }
    })
    notificationKeys.value = omitKey(notificationKeys.value, intent)
    await refreshSummary()
  } catch {
    await refreshSummary()
    if (import.meta.client) useSonner.error('Não foi possível salvar sua preferência. Tente de novo.')
  } finally {
    preferencePending.value = omitKey(preferencePending.value, pendingKey)
  }
}

async function changeStockAlert (subscription: AccountStockAlertSubscription, action: 'pause' | 'resume' | 'cancel') {
  if (preferencePending.value[subscription.ref]) return
  preferencePending.value = { ...preferencePending.value, [subscription.ref]: true }
  try {
    await $fetch(apiPath(`/api/v1/availability/${encodeURIComponent(subscription.sku)}/notify/`), {
      method: action === 'cancel' ? 'DELETE' : 'PATCH',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: action === 'cancel'
        ? { subscription_ref: subscription.ref }
        : { subscription_ref: subscription.ref, action }
    })
    if (action === 'pause' || action === 'cancel') setStockNotifyState(subscription.sku, action === 'pause' ? 'paused' : 'cancelled')
    else clearStockNotifyState(subscription.sku)
    await refreshSummary()
    if (import.meta.client) {
      useSonner.success(action === 'cancel' ? 'Aviso cancelado.' : action === 'pause' ? 'Aviso pausado.' : 'Aviso retomado.')
    }
    if (action === 'cancel') stockAlertCancelTarget.value = null
  } catch (e) {
    await refreshSummary()
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível alterar este aviso.'))
  } finally {
    preferencePending.value = omitKey(preferencePending.value, subscription.ref)
  }
}

function askStockAlertConfirmation (subscription: AccountStockAlertSubscription) {
  adultDeclared.value = false
  adultDeclarationError.value = ''
  stockAlertConfirmTarget.value = subscription
}

async function confirmStockAlert () {
  const subscription = stockAlertConfirmTarget.value
  if (!subscription || preferencePending.value[subscription.ref]) return
  adultDeclarationError.value = ''
  if (!adultDeclared.value) {
    adultDeclarationError.value = 'Confirme que você tem 18 anos ou mais.'
    return
  }
  preferencePending.value = { ...preferencePending.value, [subscription.ref]: true }
  try {
    await $fetch(apiPath(`/api/v1/availability/${encodeURIComponent(subscription.sku)}/notify/`), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { adult_declared: true, alert_type: subscription.event_type }
    })
    clearStockNotifyState(subscription.sku)
    await refreshSummary()
    stockAlertConfirmTarget.value = null
    adultDeclared.value = false
    if (import.meta.client) useSonner.success('Aviso confirmado e ativo.')
  } catch (e) {
    await refreshSummary()
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível confirmar este aviso. Tente de novo.'))
  } finally {
    preferencePending.value = omitKey(preferencePending.value, subscription.ref)
  }
}

useSeoMeta({ title: 'Preferências' })
</script>

<template>
  <main class="shop-section pt-0">
    <div class="shop-breadcrumb-bar mb-4">
      <div class="shop-container py-2">
        <UiBreadcrumbs :items="[{ label: 'Início', link: '/' }, { label: 'Conta', link: '/conta' }, { label: 'Preferências' }]" />
      </div>
    </div>
    <div class="shop-container shop-stack-block">

      <div>
        <h1 class="shop-title">Preferências</h1>
        <p class="shop-muted">Conte como você prefere o atendimento. Você pode mudar quando quiser.</p>
      </div>

      <UiSkeleton v-if="pending" class="h-48 rounded-lg" />

      <div v-else class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <UiFieldSet class="rounded-lg border bg-card p-4">
          <UiFieldLegend>Preferências alimentares</UiFieldLegend>
          <UiFieldDescription class="mb-2">
            Estas escolhas personalizam os avisos e filtros do cardápio. Não garantem ausência de alérgenos ou de contaminação cruzada.
            Confira os ingredientes de cada produto e o <NuxtLink to="/faq" class="underline">aviso sobre alérgenos</NuxtLink> antes de pedir.
          </UiFieldDescription>
          <!-- Lista vazia é leitura que falhou (#5957): chave desligada diria "não marcou" a quem marcou. -->
          <p v-if="!summary?.food_preferences?.length" class="shop-body" data-food-preferences-unread>
            Não conseguimos ler suas preferências alimentares agora. O que você marcou continua salvo. Atualize a página para tentar de novo.
          </p>
          <UiFieldGroup v-for="group in foodGroups" :key="group.note">
            <p v-if="group.note" class="mt-4 shop-meta" data-food-preferences-not-yet>{{ group.note }}</p>
            <UiField v-for="pref in group.prefs" :key="pref.key" orientation="horizontal">
              <UiFieldContent>
                <UiFieldLabel :for="`food-pref-${pref.key}`">{{ pref.label }}</UiFieldLabel>
              </UiFieldContent>
              <UiSwitch
                :id="`food-pref-${pref.key}`"
                :model-value="pref.is_active"
                :disabled="!!preferencePending[pref.key]"
                @update:model-value="toggleFood(pref)"
              />
            </UiField>
          </UiFieldGroup>
        </UiFieldSet>

        <div class="grid content-start gap-4">
          <UiFieldSet class="rounded-lg border bg-card p-4">
            <UiFieldLegend>Avisos do meu pedido</UiFieldLegend>
            <UiFieldDescription class="mb-2">
              Pedido confirmado, pagamento, pronto e entrega. Com o canal desligado, você acompanha o pedido por aqui.
            </UiFieldDescription>
            <UiFieldGroup>
              <UiField v-for="pref in summary?.notification_preferences || []" :key="pref.key" orientation="horizontal">
                <UiFieldContent>
                  <UiFieldLabel :for="`order-notices-${pref.key}`">{{ pref.label }}</UiFieldLabel>
                  <UiFieldDescription v-if="pref.order_notifications_enabled === null">
                    Não foi possível consultar. Atualize a página para tentar de novo.
                  </UiFieldDescription>
                </UiFieldContent>
                <UiSwitch
                  :id="`order-notices-${pref.key}`"
                  :model-value="pref.order_notifications_enabled === true"
                  :disabled="pref.order_notifications_enabled === null || !!preferencePending[`order:${pref.key}`]"
                  @update:model-value="setNotification('order', pref.key, !pref.order_notifications_enabled)"
                />
              </UiField>
            </UiFieldGroup>
          </UiFieldSet>

          <UiFieldSet class="rounded-lg border bg-card p-4">
            <UiFieldLegend>Novidades</UiFieldLegend>
            <UiFieldDescription class="mb-2">
              Só enviamos pelos canais que você ligar. Desligar aqui não muda os avisos do seu pedido nem os de produtos que você pediu.
            </UiFieldDescription>
            <UiFieldGroup>
              <UiField v-for="pref in summary?.notification_preferences || []" :key="pref.key" orientation="horizontal">
                <UiFieldContent>
                  <UiFieldLabel :for="`notification-pref-${pref.key}`">{{ pref.label }}</UiFieldLabel>
                  <UiFieldDescription>{{ pref.description }}</UiFieldDescription>
                </UiFieldContent>
                <UiSwitch
                  :id="`notification-pref-${pref.key}`"
                  :model-value="pref.enabled"
                  :disabled="!!preferencePending[`news:${pref.key}`]"
                  @update:model-value="setNotification('news', pref.key, !pref.enabled)"
                />
              </UiField>
            </UiFieldGroup>
          </UiFieldSet>
        </div>

        <UiFieldSet v-if="summary?.stock_alert_subscriptions?.length" id="avisos-produtos" class="scroll-mt-24 rounded-lg border bg-card p-4 lg:col-span-2">
          <UiFieldLegend>Avisos de produtos</UiFieldLegend>
          <UiFieldDescription class="mb-2">
            Cada aviso vale para este produto e continua nas próximas ocorrências até você pausar ou cancelar.
          </UiFieldDescription>
          <p v-if="whatsappOff" class="mb-2 shop-body" role="status" data-stock-alerts-off>
            Estes avisos não estão chegando, porque o WhatsApp está desligado em Avisos do meu pedido e em Novidades. Para receber, ligue o WhatsApp em uma das duas.
          </p>
          <UiFieldGroup>
            <UiField v-for="subscription in summary.stock_alert_subscriptions" :key="subscription.ref" orientation="horizontal">
              <UiFieldContent>
                <UiFieldLabel>{{ subscription.product_name }}</UiFieldLabel>
                <UiFieldDescription>
                  <template v-if="subscription.requires_adult_confirmation">
                    Confirme sua maioridade novamente para voltar a receber este aviso.
                  </template>
                  <template v-else>
                    {{ subscription.event_label }} · {{ subscription.active ? 'Ativo' : 'Pausado' }}
                  </template>
                </UiFieldDescription>
              </UiFieldContent>
              <div class="flex flex-wrap justify-end gap-2">
                <UiButton
                  v-if="subscription.requires_adult_confirmation"
                  variant="outline"
                  size="sm"
                  :loading="!!preferencePending[subscription.ref]"
                  @click="askStockAlertConfirmation(subscription)"
                >
                  Confirmar novamente
                </UiButton>
                <UiButton
                  v-else
                  variant="outline"
                  size="sm"
                  :loading="!!preferencePending[subscription.ref]"
                  @click="changeStockAlert(subscription, subscription.active ? 'pause' : 'resume')"
                >
                  {{ subscription.active ? 'Pausar' : 'Retomar' }}
                </UiButton>
                <UiButton
                  variant="ghost"
                  size="sm"
                  :disabled="!!preferencePending[subscription.ref]"
                  @click="stockAlertCancelTarget = subscription"
                >
                  Cancelar
                </UiButton>
              </div>
            </UiField>
          </UiFieldGroup>
        </UiFieldSet>
      </div>

      <BottomSheet
        :open="!!stockAlertConfirmTarget"
        max-width="sm"
        title="Confirme este aviso"
        description="Usaremos o WhatsApp confirmado na sua conta. O aviso continua ativo até você pausar ou cancelar."
        @update:open="open => { if (!open) stockAlertConfirmTarget = null }"
      >
        <form class="shop-stack-block px-4 py-4" @submit.prevent="confirmStockAlert">
          <p v-if="stockAlertConfirmTarget" class="shop-body">{{ stockAlertConfirmTarget.product_name }}</p>
          <label class="flex items-start gap-3 text-sm leading-5">
            <UiCheckbox v-model="adultDeclared" aria-label="Confirmar maioridade para este aviso" class="mt-0.5" />
            <span>Declaro ter 18 anos ou mais e quero continuar recebendo este aviso.</span>
          </label>
          <p v-if="adultDeclarationError" class="shop-meta text-destructive" role="alert" data-decisive="error">{{ adultDeclarationError }}</p>
          <UiButton
            type="submit"
            size="lg"
            class="w-full"
            icon="lucide:bell"
            :loading="!!(stockAlertConfirmTarget && preferencePending[stockAlertConfirmTarget.ref])"
          >
            Confirmar e ativar
          </UiButton>
          <UiButton
            type="button"
            variant="ghost"
            size="sm"
            class="-ml-2 self-start text-muted-foreground hover:text-foreground"
            @click="stockAlertConfirmTarget = null"
          >
            Agora não
          </UiButton>
        </form>
      </BottomSheet>

      <UiAlertDialog
        :open="!!stockAlertCancelTarget"
        @update:open="open => { if (!open) stockAlertCancelTarget = null }"
      >
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>Cancelar este aviso?</UiAlertDialogTitle>
            <UiAlertDialogDescription>
              O cancelamento é definitivo para este aviso, e o seu número é apagado junto. Mensagens já
              aceitas pelo provedor não podem ser retiradas.
            </UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <UiAlertDialogFooter>
            <UiAlertDialogCancel>Voltar</UiAlertDialogCancel>
            <UiAlertDialogAction
              v-if="stockAlertCancelTarget"
              variant="destructive"
              :disabled="!!preferencePending[stockAlertCancelTarget.ref]"
              @click="changeStockAlert(stockAlertCancelTarget, 'cancel')"
            >
              Cancelar aviso
            </UiAlertDialogAction>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>
    </div>
  </main>
</template>
