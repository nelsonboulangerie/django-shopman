<script setup lang="ts">
import type { WhatsappClaimResponse } from '~/composables/useWhatsappReturn'

// O botão "Liberar o Chrome no Windows" da resposta do WhatsApp ao login começado no
// COMPUTADOR (decisão do dono de 23/10): abrir esta página É o toque de liberar, e a aba do
// computador entra em seguida. Se ela abrir no mesmo navegador de onde o login começou, a
// sessão é a de origem e a página entra ali mesmo.
//
// No CELULAR a resposta não tem botão de volta (DEV-2026-123): a aba de origem entra quando
// a mensagem chega, e qualquer botão abria o navegador do WhatsApp por cima.
//
// A prévia do link no WhatsApp não roda script e não vê o fragmento (#…), então ela não
// libera ninguém. A referência sai da barra de endereço assim que é lida.

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const session = useShopSession()
const state = ref<'working' | 'computer' | 'gone'>('working')
const releaseTarget = ref('')

useSeoMeta({
  title: 'Liberar a loja',
  robots: 'noindex, nofollow',
})
useHead({ meta: [{ name: 'referrer', content: 'no-referrer' }] })

onMounted(async () => {
  const releaseRef = window.location.hash.replace(/^#/, '').trim()
  window.history.replaceState(window.history.state, '', window.location.pathname)
  if (!releaseRef) {
    state.value = 'gone'
    return
  }
  try {
    const response = await $fetch<{ released: boolean, release_target?: string }>(
      apiPath('/api/v1/auth/whatsapp/release/'),
      {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include',
        body: { ref: releaseRef },
      },
    )
    releaseTarget.value = response.release_target || ''
  } catch {
    state.value = 'gone'
    return
  }
  if (await enterHere()) return
  state.value = 'computer'
})

/** A liberação é deste navegador? Então entra aqui, sem mandar a pessoa a outro lugar. */
async function enterHere (): Promise<boolean> {
  try {
    const claimed = await $fetch<WhatsappClaimResponse>(apiPath('/api/v1/auth/whatsapp/claim/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
    })
    if (claimed?.status !== 'done') return false
    session.setFromAuthSession(claimed)
    const redirect = claimed.redirect || '/'
    await navigateTo(redirect.startsWith('/') && !redirect.startsWith('//') ? redirect : '/', { replace: true })
    return true
  } catch {
    // silêncio-deliberado: sem entrar aqui, a tela diz que a liberação valeu e onde entrar ("Pronto, pode voltar ao computador")
    return false
  }
}
</script>

<template>
  <main class="shop-section">
    <div class="shop-container max-w-md shop-stack-block" data-login-release>
      <template v-if="state === 'computer'">
        <h1 class="shop-title">
          Pronto, pode voltar ao computador
        </h1>
        <p class="shop-muted">
          {{ releaseTarget ? `Liberamos ${releaseTarget}.` : 'Liberamos o navegador onde você começou.' }}
          A loja entra sozinha por lá, em instantes. Nada mais precisa ser feito aqui.
        </p>
      </template>

      <template v-else-if="state === 'gone'">
        <h1 class="shop-title">
          Este pedido de entrada já não vale
        </h1>
        <p class="shop-muted">
          Ele passou de 10 minutos ou foi encerrado. Na loja, toque em “Abrir o WhatsApp”
          de novo e envie a nova mensagem.
        </p>
      </template>

      <div v-else class="flex items-center gap-3" aria-live="polite">
        <Icon name="lucide:loader-circle" class="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
        <p class="shop-muted">
          Um instante…
        </p>
      </div>
    </div>
  </main>
</template>
