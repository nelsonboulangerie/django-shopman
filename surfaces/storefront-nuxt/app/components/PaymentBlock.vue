<script setup lang="ts">
import type { TrackingPromiseProjection, TrackingCopyProjection } from '~/types/shopman'
import { canSimulatePayment, isHostedCheckout } from '~/presentation/payment'

// Bloco de pagamento INLINE no acompanhamento (PAYMENT-TRACKING-MERGE). Não é
// mais uma tela: o promise carrega o método e o payload (QR/copia-e-cola/link do
// cartão), e o countdown/poll/SSE vivem na própria página de acompanhamento (o
// prazo do Pix é o `promise.deadline_at`). Aqui só desenhamos o que pagar.
const props = defineProps<{
  promise: TrackingPromiseProjection
  copy: TrackingCopyProjection
  totalDisplay: string
  mockEnabled: boolean
  mockPending: boolean
}>()

const emit = defineEmits<{ (e: 'mock-confirm'): void }>()

// Só depois de o cliente tocar no botão faz sentido dizer "não abriu?".
const tentouAbrirCheckout = ref(false)

const method = computed(() => props.promise.payment_method)
const hasPixCode = computed(() => Boolean(props.promise.pix_qr_code || props.promise.pix_copy_paste))
// Cartão da loja OU link do balcão: os dois abrem a URL do gateway.
const abreCheckout = computed(() => isHostedCheckout(method.value))
const isPix = computed(() => method.value === 'pix')
// Pix ainda sem código não é ação do cliente: pode ser a janela curta de geração
// do gateway, especialmente depois do aceite no `timing=post_commit`.
const esperandoCodigoPix = computed(() => isPix.value && !hasPixCode.value)
// A caixa de captura simulada. A regra mora em presentation/payment.ts, junto
// com a que a página usa para mostrar o bloco — uma pergunta, um dono.
const podeSimular = computed(() => canSimulatePayment({
  payment_method: method.value,
  mock_payment_enabled: props.mockEnabled,
}))

// Copia e cola (laudo 23/10, U4). A Clipboard API falha de verdade: navegador
// embutido do Instagram/WhatsApp, permissão negada, página fora de HTTPS. Antes a
// falha virava exceção solta e o cliente tocava num botão que não fazia nada, com
// o código cortado por reticências. Agora o código aparece INTEIRO num campo
// somente leitura; copiar tenta a API, depois o copiar do próprio navegador sobre
// o texto selecionado, e se nada der o código fica selecionado com a instrução.
type CopyState = 'idle' | 'copied' | 'failed'
const copyState = ref<CopyState>('idle')
const pixField = ref<{ $el?: HTMLTextAreaElement } | null>(null)
let copiedTimer: ReturnType<typeof setTimeout> | null = null

function selectPixCode (): HTMLTextAreaElement | null {
  const el = pixField.value?.$el
  if (!el || typeof el.select !== 'function') return null
  el.focus()
  el.select()
  el.setSelectionRange?.(0, el.value.length)
  return el
}

async function writeToClipboard (text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // silêncio-deliberado: segue para o copiar do navegador logo abaixo, que diz se deu certo
  }
  try {
    return selectPixCode() !== null && document.execCommand('copy')
  } catch {
    // silêncio-deliberado: o false vira "não copiou" na tela (copyState failed) e o código fica selecionado
    return false
  }
}

async function copyPix () {
  const code = props.promise.pix_copy_paste
  if (!code || !import.meta.client) return
  if (copiedTimer) clearTimeout(copiedTimer)
  if (await writeToClipboard(code)) {
    copyState.value = 'copied'
    useSonner.success(props.copy.pix_copied)
    copiedTimer = setTimeout(() => { copyState.value = 'idle' }, 4000)
    return
  }
  copyState.value = 'failed'
  selectPixCode()
}

onBeforeUnmount(() => { if (copiedTimer) clearTimeout(copiedTimer) })

// QR recolhido no celular (WP-L07). Só recolhe quando há código para copiar:
// sem copia-e-cola, o QR é o único caminho e fica à vista em qualquer largura.
const qrAberto = ref(false)
const qrRecolhido = computed(() => Boolean(props.promise.pix_copy_paste) && !qrAberto.value)
</script>

<template>
  <UiCard>
    <UiCardHeader>
      <p class="shop-muted text-sm">{{ copy.total_label }}</p>
      <UiCardTitle>{{ totalDisplay }}</UiCardTitle>
      <UiCardDescription>{{ promise.payment_method_label || 'Pagamento' }}</UiCardDescription>
    </UiCardHeader>
    <UiCardContent class="space-y-4">
      <!-- Cartão ou link: ambiente seguro externo (Stripe). -->
      <div v-if="abreCheckout && promise.checkout_url" class="shop-stack-block rounded-lg border p-4">
        <div class="flex items-start gap-3">
          <Icon name="lucide:shield-check" :size="22" class="mt-0.5 shrink-0 text-emerald-600" />
          <div class="space-y-1">
            <p class="shop-item-title font-semibold text-foreground">Pagamento seguro</p>
            <p class="shop-muted">{{ copy.card_intro }}</p>
            <p class="shop-meta">{{ copy.card_security_note }}</p>
          </div>
        </div>
        <UiButton :href="promise.checkout_url" target="_blank" rel="noopener noreferrer" class="w-full" size="lg" icon="lucide:credit-card" @click="tentouAbrirCheckout = true">
          Pagar com cartão
        </UiButton>
        <p v-if="tentouAbrirCheckout" class="shop-meta text-center">Não abriu? Toque no botão novamente.</p>
      </div>

      <!-- Lugar reservado para o código do Pix (ainda nascendo). -->
      <div v-if="esperandoCodigoPix" class="flex flex-col items-center gap-3 py-2">
        <div class="flex size-48 max-w-full items-center justify-center rounded-lg border border-dashed text-muted-foreground">
          <Icon name="lucide:qr-code" class="size-12 motion-safe:animate-pulse" />
        </div>
        <p class="shop-meta text-center" data-decisive="state">{{ copy.pix_pending_note }}</p>
      </div>

      <!-- Pix com código (WP-L07, P1-09). O countdown do prazo já é mostrado no
           painel de status (promise.deadline_at), logo acima deste cartão.
           Celular: o QR não serve no próprio aparelho, então o primeiro gesto é
           copiar o código; o QR fica recolhido em "Mostrar QR Code". Computador
           (md+): o QR vem primeiro e sempre à vista, para ler com o celular.
           A ordem é CSS (md:order-first), não JS: o SSR já sai certo nas duas. -->
      <div v-if="hasPixCode" class="flex flex-col gap-4" data-pix-block>
        <div v-if="promise.pix_copy_paste" class="flex flex-col gap-2" data-pix-copy>
          <p class="shop-meta">{{ copy.pix_copy_label }}</p>
          <UiButton
            size="lg"
            :icon="copyState === 'copied' ? 'lucide:check' : 'lucide:copy'"
            class="w-full md:w-auto md:self-start"
            data-pix-copy-button
            @click="copyPix"
          >
            {{ copyState === 'copied' ? 'Copiado' : copy.pix_copy_btn }}
          </UiButton>
          <!-- O código inteiro, sempre: é o plano B quando copiar não funciona. -->
          <UiTextarea
            id="pix-copy-paste"
            ref="pixField"
            :model-value="promise.pix_copy_paste"
            readonly
            :rows="4"
            spellcheck="false"
            aria-label="Código Pix copia e cola"
            class="min-h-0 resize-none break-all bg-muted font-mono text-xs leading-relaxed md:text-xs"
            data-pix-copy-field
            @focus="selectPixCode"
          />
          <p v-if="copyState === 'failed'" class="shop-meta text-foreground" role="status" data-pix-copy-fallback data-decisive="error">
            Não deu para copiar por aqui. O código acima já está selecionado: toque e segure nele e escolha Copiar.
          </p>
          <p v-else class="sr-only" role="status">{{ copyState === 'copied' ? copy.pix_copied : '' }}</p>
        </div>

        <div v-if="promise.pix_qr_code" class="flex flex-col items-center gap-3 md:order-first" data-pix-qr>
          <UiButton
            v-if="promise.pix_copy_paste"
            variant="outline"
            :icon="qrAberto ? 'lucide:chevron-up' : 'lucide:qr-code'"
            class="w-full md:hidden"
            :aria-expanded="qrAberto"
            aria-controls="pix-qr-code"
            data-pix-qr-toggle
            @click="qrAberto = !qrAberto"
          >
            {{ qrAberto ? 'Esconder QR Code' : 'Mostrar QR Code' }}
          </UiButton>
          <div
            id="pix-qr-code"
            :class="qrRecolhido ? 'hidden md:flex' : 'flex'"
            class="flex-col items-center gap-3"
            data-pix-qr-content
          >
            <div class="rounded-lg border bg-white p-4">
              <img :src="promise.pix_qr_code" alt="QR Code Pix" class="size-48 max-w-full" />
            </div>
            <p class="shop-muted text-center">{{ copy.pix_instruction }}</p>
          </div>
        </div>

        <p class="shop-meta" data-decisive="state">{{ copy.pix_auto_update_note }}</p>
      </div>

      <!-- Cartão sem página do gateway (payment_mock): sem isto o bloco ficaria
           só com o total, e o testador não saberia o que fazer. -->
      <div v-if="abreCheckout && !promise.checkout_url && podeSimular" class="shop-stack-tight rounded-lg border p-4">
        <div class="flex items-start gap-3">
          <Icon name="lucide:credit-card" :size="22" class="mt-0.5 shrink-0 text-muted-foreground" />
          <p class="shop-muted">Neste ambiente o cartão não abre a página do gateway. Use a captura simulada abaixo.</p>
        </div>
      </div>

      <!-- Ambiente de teste: captura por gateway simulado (DEBUG/staging). -->
      <div v-if="podeSimular" class="shop-stack-tight rounded-lg border border-cta bg-cta/10 p-4">
        <div class="flex items-start gap-3">
          <Icon name="lucide:flask-conical" :size="22" class="mt-0.5 shrink-0 text-cta" />
          <div class="min-w-0">
            <p class="shop-item-title font-semibold text-foreground">Pagamento de teste</p>
            <p class="shop-meta">Use este botão para confirmar o pagamento neste ambiente de teste.</p>
          </div>
        </div>
        <UiButton
          variant="default"
          size="lg"
          class="w-full justify-center bg-cta text-cta-foreground hover:bg-cta/90 hover:text-cta-foreground"
          icon="lucide:flask-conical"
          :loading="mockPending"
          @click="emit('mock-confirm')"
        >
          Simular pagamento
        </UiButton>
      </div>
    </UiCardContent>
  </UiCard>
</template>
