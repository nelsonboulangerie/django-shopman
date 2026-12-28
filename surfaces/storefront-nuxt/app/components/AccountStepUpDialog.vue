<script setup lang="ts">
// Confirmação por código no número da conta (#3451, DEV-2026-287). A API recusa com
// `step_up_required` quando a sessão só conhece o número e o gesto mexe no cadastro; esta
// caixa manda o código para o número de hoje, confirma no step-up e avisa quem a abriu,
// que refaz o gesto. Molde: a caixa do perfil (`conta/perfil.vue`).
import { authPhonePayload, displayE164Phone } from '~/utils/authPhone'

const props = defineProps<{
  open: boolean
  purpose: 'address' | 'order' | 'not_me'
  title?: string
  description: string
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  confirmed: []
}>()

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const session = useShopSession()

const isOpen = computed({
  get: () => props.open,
  set: value => emit('update:open', value)
})
const code = ref<number[]>([])
const pending = ref(false)
const sendPending = ref(false)
const sent = ref(false)
const issue = ref('')
const codeStr = computed(() => code.value.join('').slice(0, 6))
const phone = computed(() => session.customerPhone.value || '')
const phoneLabel = computed(() => displayE164Phone(phone.value) || 'o número da conta')
// A espera de reenvio sem código que valha (#3241): a tela conta o tempo, sem erro.
const { waitSeconds, fromCooldown, reset: resetWait } = useResendWait(isOpen)

async function sendCode () {
  if (sendPending.value) return
  sendPending.value = true
  issue.value = ''
  resetWait()
  try {
    await $fetch(apiPath('/api/auth/request-code/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: authPhonePayload(phone.value, 'BR')
    })
    sent.value = true
  } catch (e) {
    if (fromCooldown(httpError(e).data as Record<string, unknown> | null | undefined)) return
    issue.value = errorDetail(e, 'Não foi possível enviar o código agora.')
  } finally {
    sendPending.value = false
  }
}

async function confirm () {
  if (pending.value || codeStr.value.length !== 6) return
  pending.value = true
  issue.value = ''
  try {
    await $fetch(apiPath('/api/v1/account/step-up/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { code: codeStr.value, purpose: props.purpose }
    })
    isOpen.value = false
    emit('confirmed')
  } catch (e) {
    issue.value = errorDetail(e, 'Código inválido ou expirado.')
    code.value = []
  } finally {
    pending.value = false
  }
}

watch(() => props.open, (open) => {
  if (!open) return
  code.value = []
  issue.value = ''
  sent.value = false
  sendCode()
}, { immediate: true })
</script>

<template>
  <UiDialog v-model:open="isOpen">
    <UiDialogContent data-step-up-dialog>
      <UiDialogHeader>
        <UiDialogTitle>{{ title || 'Confirme que a conta é sua' }}</UiDialogTitle>
        <UiDialogDescription>
          {{ description }} Ele vai para {{ phoneLabel }}.
        </UiDialogDescription>
      </UiDialogHeader>
      <UiAlert v-if="issue" variant="destructive">
        <UiAlertTitle>Não foi possível confirmar</UiAlertTitle>
        <UiAlertDescription>{{ issue }}</UiAlertDescription>
      </UiAlert>
      <p v-else-if="waitSeconds > 0" class="shop-meta" role="status" data-step-up-wait>
        {{ resendWaitMessage(waitSeconds) }}
      </p>
      <div class="space-y-2">
        <UiPinInput
          v-model="code"
          :input-count="6"
          type="number"
          otp
          :disabled="!sent"
          :aria-invalid="!!issue"
          class="justify-between sm:justify-start"
        />
        <UiButton
          variant="link"
          size="sm"
          class="px-0"
          :loading="sendPending"
          :disabled="sendPending || waitSeconds > 0"
          @click="sendCode"
        >
          {{ sent ? 'Reenviar código' : 'Enviar código' }}
        </UiButton>
      </div>
      <UiDialogFooter>
        <UiButton variant="ghost" :disabled="pending" data-step-up-cancel @click="isOpen = false">Cancelar</UiButton>
        <UiButton :loading="pending" :disabled="pending || codeStr.length !== 6" data-step-up-confirm @click="confirm">
          Confirmar
        </UiButton>
      </UiDialogFooter>
    </UiDialogContent>
  </UiDialog>
</template>
