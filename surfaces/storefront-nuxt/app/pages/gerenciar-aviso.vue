<script setup lang="ts">
interface StockAlertManagementState {
  ok: boolean
  sku: string
  product_name: string
  event_label: string
  state: 'active' | 'paused' | 'cancelled'
  messages_off?: boolean
  can_pause: boolean
  can_resume: boolean
  can_cancel: boolean
  suppressed_deliveries: number
  accepted_deliveries: number
  unresolved_deliveries: number
  delivery_note: string
}

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const capability = ref('')
const alertState = ref<StockAlertManagementState | null>(null)
const pending = ref(true)
const changing = ref(false)
const error = ref('')
const { setStockNotifyState, clearStockNotifyState } = useStockNotifyTransientState()
const stateLabel = computed(() => alertState.value?.state === 'paused'
  ? 'Pausado'
  : alertState.value?.state === 'cancelled' ? 'Cancelado' : alertState.value?.messages_off ? 'Não está chegando' : 'Anotado'
)
const stateDescription = computed(() => alertState.value?.state === 'paused'
  ? 'Aviso pausado. Você pode retomá-lo para ocorrências futuras.'
  : alertState.value?.state === 'cancelled'
    ? 'Aviso cancelado e o seu número apagado. No cardápio, Me avise ficará disponível novamente.'
    : alertState.value?.messages_off ? 'Este aviso não está chegando: o WhatsApp está desligado.' : 'Aviso anotado e ativo para as próximas ocorrências.'
)
const stateIcon = computed(() => alertState.value?.state === 'paused'
  ? 'lucide:pause'
  : alertState.value?.state === 'cancelled' ? 'lucide:bell-off' : 'lucide:bell-ring'
)

useSeoMeta({
  title: 'Gerenciar aviso',
  robots: 'noindex, nofollow',
})
useHead({ meta: [{ name: 'referrer', content: 'no-referrer' }] })

function capabilityHeaders(extra: Record<string, string> = {}) {
  return { ...extra, 'X-Stock-Alert-Capability': capability.value }
}

async function loadState() {
  try {
    alertState.value = await $fetch<StockAlertManagementState>(apiPath('/api/v1/stock-alert/manage/'), {
      method: 'GET',
      headers: capabilityHeaders(),
      credentials: 'include',
    })
  } catch (e) {
    error.value = errorDetail(e, 'Este link de gestão não é válido.')
  } finally {
    pending.value = false
  }
}

async function changeState(action: 'pause' | 'resume') {
  if (changing.value) return
  changing.value = true
  error.value = ''
  try {
    alertState.value = await $fetch<StockAlertManagementState>(apiPath('/api/v1/stock-alert/manage/'), {
      method: 'PATCH',
      headers: capabilityHeaders(await csrfHeaders()),
      credentials: 'include',
      body: { action },
    })
    if (action === 'pause') setStockNotifyState(alertState.value.sku, 'paused')
    else clearStockNotifyState(alertState.value.sku)
    useSonner.success(action === 'pause' ? 'Aviso pausado.' : 'Aviso retomado para as próximas ocorrências.')
  } catch (e) {
    error.value = errorDetail(e, 'Não foi possível alterar este aviso.')
  } finally {
    changing.value = false
  }
}

async function cancelAlert() {
  if (changing.value) return
  changing.value = true
  error.value = ''
  try {
    alertState.value = await $fetch<StockAlertManagementState>(apiPath('/api/v1/stock-alert/manage/'), {
      method: 'DELETE',
      headers: capabilityHeaders(await csrfHeaders()),
      credentials: 'include',
    })
    setStockNotifyState(alertState.value.sku, 'cancelled')
    useSonner.success('Aviso cancelado.')
  } catch (e) {
    error.value = errorDetail(e, 'Não foi possível cancelar este aviso.')
  } finally {
    changing.value = false
  }
}

onMounted(() => {
  capability.value = window.location.hash.replace(/^#/, '').trim()
  window.history.replaceState(window.history.state, '', window.location.pathname)
  if (!capability.value) {
    error.value = 'Este link de gestão não é válido.'
    pending.value = false
    return
  }
  void loadState()
})
</script>

<template>
  <main class="shop-section">
    <div class="shop-container mx-auto max-w-xl shop-stack-block">
      <div>
        <h1 class="shop-title">Gerenciar este aviso</h1>
        <p class="shop-muted">Este link controla somente o aviso que veio na sua mensagem.</p>
      </div>

      <UiSkeleton v-if="pending" class="h-48 rounded-lg" />
      <UiAlert v-else-if="error" role="alert" variant="destructive">
        <UiAlertDescription>{{ error }}</UiAlertDescription>
      </UiAlert>
      <UiCard v-else-if="alertState" class="p-4">
        <div class="shop-stack-block">
          <div>
            <p class="font-semibold">{{ alertState.product_name }}</p>
            <p class="shop-muted">{{ alertState.event_label }}</p>
          </div>

          <div role="status" aria-live="polite">
            <UiButton
              disabled
              variant="outline"
              size="sm"
              :icon="stateIcon"
              class="disabled:opacity-100"
              :aria-label="stateDescription"
              :title="stateDescription"
            >
              {{ stateLabel }}
            </UiButton>
          </div>

          <div v-if="alertState.messages_off" class="shop-stack-block" data-stock-alert-messages-off>
            <p class="shop-body">Suas mensagens estão desligadas, e este aviso não está chegando. Ligue o WhatsApp em Preferências para receber.</p>
            <UiButton to="/conta/preferencias" class="w-full sm:w-auto" icon="lucide:sliders-horizontal">Abrir Preferências</UiButton>
          </div>

          <p class="shop-meta text-muted-foreground">{{ alertState.delivery_note }}</p>
          <p v-if="alertState.unresolved_deliveries" class="shop-meta text-warning">
            Há {{ alertState.unresolved_deliveries }} envio com resultado ainda não confirmado pelo provedor.
          </p>

          <div class="flex flex-col gap-2 sm:flex-row">
            <UiButton
              v-if="alertState.can_pause"
              variant="outline"
              :loading="changing"
              icon="lucide:pause"
              @click="changeState('pause')"
            >
              Pausar aviso
            </UiButton>
            <UiButton
              v-if="alertState.can_resume"
              :loading="changing"
              icon="lucide:play"
              @click="changeState('resume')"
            >
              Retomar para próximas ocorrências
            </UiButton>
            <UiAlertDialog v-if="alertState.can_cancel">
              <UiAlertDialogTrigger as-child>
                <UiButton variant="ghost" :disabled="changing" icon="lucide:bell-off">Cancelar aviso</UiButton>
              </UiAlertDialogTrigger>
              <UiAlertDialogContent>
                <UiAlertDialogHeader>
                  <UiAlertDialogTitle>Cancelar este aviso?</UiAlertDialogTitle>
                  <UiAlertDialogDescription>
                    O cancelamento é definitivo para este aviso, e o seu número é apagado junto. Mensagens já
                    aceitas pelo provedor não podem ser retiradas.
                  </UiAlertDialogDescription>
                </UiAlertDialogHeader>
                <UiAlertDialogFooter>
                  <UiAlertDialogCancel :disabled="changing">Voltar</UiAlertDialogCancel>
                  <UiAlertDialogAction variant="destructive" :disabled="changing" @click="cancelAlert">
                    Cancelar aviso
                  </UiAlertDialogAction>
                </UiAlertDialogFooter>
              </UiAlertDialogContent>
            </UiAlertDialog>
          </div>
        </div>
      </UiCard>

      <UiButton to="/menu" variant="ghost" icon="lucide:utensils">Voltar ao cardápio</UiButton>
    </div>
  </main>
</template>
