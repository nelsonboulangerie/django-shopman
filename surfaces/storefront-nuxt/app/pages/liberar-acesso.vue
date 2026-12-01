<script setup lang="ts">
import type { WhatsappClaimResponse } from '~/composables/useWhatsappReturn'
import { returnToOrigin, type ReturnToOrigin } from '~/utils/returnToOrigin'

// O botão da resposta do WhatsApp ao login começado no site.
//
// - COMPUTADOR ("Liberar o Chrome no Windows", decisão do dono de 23/10): abrir esta página
//   É o toque de liberar. A aba do computador entra em seguida.
// - CELULAR ("Voltar à loja", DEV-2026-112): a aba de origem já entrou quando a mensagem
//   chegou. No iPhone esta página abre no navegador embutido do WhatsApp, que NÃO entra
//   (nenhuma sessão escondida nasce aqui): ela devolve a pessoa ao navegador de onde veio,
//   sozinha quando o aparelho deixa, com UM botão de nome certo quando não deixa. O app
//   instalado no iPhone não tem endereço que o abra: a página só diz para voltar.
//   Quando abre no MESMO navegador (Chrome no Android), a sessão é a de origem e a página
//   entra ali mesmo.
//
// A prévia do link no WhatsApp não roda script e não vê o fragmento (#…), então ela não
// libera ninguém. A referência sai da barra de endereço assim que é lida.

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const session = useShopSession()
const state = ref<'working' | 'computer' | 'phone' | 'gone'>('working')
const releaseTarget = ref('')
const back = ref<ReturnToOrigin>({ url: '', label: '', line: '' })

useSeoMeta({
  title: 'Voltar à loja',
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
  let returnVia = ''
  try {
    const response = await $fetch<{ released: boolean, release_target?: string, return_via?: string }>(
      apiPath('/api/v1/auth/whatsapp/release/'),
      {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include',
        body: { ref: releaseRef },
      },
    )
    releaseTarget.value = response.release_target || ''
    returnVia = response.return_via || ''
  } catch {
    state.value = 'gone'
    return
  }
  if (await enterHere()) return
  if (!returnVia) {
    state.value = 'computer'
    return
  }
  back.value = returnToOrigin(returnVia, window.location.host)
  state.value = 'phone'
  // Sozinha, sem toque, quando o navegador do WhatsApp deixa. Se ele barrar, fica o botão.
  if (back.value.url) window.location.href = back.value.url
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
    return false
  }
}
</script>

<template>
  <main class="shop-section">
    <div class="shop-container max-w-md shop-stack-block" data-login-release>
      <template v-if="state === 'phone'">
        <h1 class="shop-title">
          Pronto, você já entrou
        </h1>
        <p class="shop-muted" data-login-release-line>
          {{ back.line }}
        </p>
        <UiButton
          v-if="back.url"
          :href="back.url"
          size="lg"
          icon="lucide:arrow-left"
          class="w-full justify-center"
          data-login-release-back
        >
          {{ back.label }}
        </UiButton>
      </template>

      <template v-else-if="state === 'computer'">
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
