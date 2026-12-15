<script setup lang="ts">
import { isInAppBrowser, systemBrowserUrl } from '~/composables/useBrowserHandoff'
import { LOGIN_ADULT_DECLARATION_LEAD, LOGIN_TERMS_LINK_LABEL, accessLinkLanding } from '~/presentation/auth'

// Magic-link bridge: the customer arrives from a notification at `/a?t=<token>`.
// We exchange the token through the BFF (`/api/auth/access/`), so the session
// cookie is set on the store host, then navigate to the backend-derived
// destination. The token (not a `next` param) decides where they land — no
// open-redirect surface.
interface AccessResponse {
  ok?: boolean
  redirect?: string
  is_authenticated?: boolean
  customer_name?: string
  customer_phone?: string
  requires_welcome?: boolean
  welcome_asks_name?: boolean
  welcome_suggested_name?: string
  // Handoff do site expirou: entrou logado, mas a sacola não veio (link vencido).
  handoff_expired?: boolean
  notice?: string
}

const route = useRoute()
const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const session = useShopSession()

const token = computed(() => String(route.query.t || '').trim())
const failed = ref(false)
const exchanging = ref(false)
const crossingToSystemBrowser = ref(false)
const bridgeMessage = computed(() => crossingToSystemBrowser.value
  ? 'Abrindo no seu navegador…'
  : 'Entrando na sua conta…'
)

async function trySystemBrowserHandoff (redirect: string) {
  if (!import.meta.client || !isInAppBrowser()) return false
  try {
    const handoff = await $fetch<{ url: string }>(apiPath('/api/v1/auth/handoff/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { next: redirect }
    })
    if (!handoff?.url) return false
    crossingToSystemBrowser.value = true
    window.location.href = systemBrowserUrl(handoff.url)
    window.setTimeout(() => {
      void navigateTo(redirect)
    }, 1600)
    return true
  } catch {
    // silêncio-deliberado: sem a ponte ao navegador do sistema, a pessoa entra aqui mesmo (navigateTo logo depois)
    return false
  }
}

async function exchangeToken () {
  if (!token.value) {
    failed.value = true
    return
  }
  exchanging.value = true

  // ⚠️ Tira o token da barra de endereço antes de qualquer coisa. Ele é um crachá: deixá-lo
  // ali o deixa no histórico do navegador, na barra do navegador embutido do WhatsApp e em
  // qualquer print tirado depois. A troca já foi lida da rota; a URL não precisa mais dele.
  const clean = window.location.pathname
  window.history.replaceState(window.history.state, '', clean)

  try {
    const response = await $fetch<AccessResponse>(apiPath('/api/auth/access/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { token: token.value }
    })
    session.setFromAuthSession(response)
    // Sacola não veio (handoff expirou): aviso gentil que sobrevive à navegação (Sonner
    // vive no layout). O login segue normal; só comunicamos a sacola ausente.
    if (response.handoff_expired && response.notice) useSonner(response.notice)
    // Boas-vindas pendentes = SÓ o nome (veio do WhatsApp, ainda não confirmado):
    // o destino passa pelo passo do nome em /entrar, com o campo já semeado pela
    // sessão (welcome_suggested_name) e o destino original preservado em `next`.
    // O convite de novidades não desvia ninguém: sobe como sheet no destino.
    const asksName = response.welcome_asks_name ?? response.requires_welcome
    const redirect = accessLinkLanding(
      response.redirect || '/',
      !!(response.is_authenticated && asksName)
    )
    if (await trySystemBrowserHandoff(redirect)) return
    await navigateTo(redirect)
  } catch {
    // O reclique é respondido pelo SERVIDOR (200 com `already_authenticated`), porque só
    // ele sabe se existe sessão no cookie — numa carga nova o estado daqui nasce vazio.
    // Cair aqui é falha de verdade: token inválido e ninguém identificado.
    failed.value = true
  } finally {
    exchanging.value = false
  }
}

onMounted(async () => {
  if (!token.value) {
    failed.value = true
    return
  }

  // O link do ManyChat pode abrir no WebView do WhatsApp. Primeiro consumimos o
  // token, para a sessão/sacola nascerem; só depois tentamos atravessar para o
  // navegador do sistema com um handoff curto.
  await exchangeToken()
})

useSeoMeta({
  title: 'Entrando…',
  robots: 'noindex'
})
</script>

<template>
  <main class="shop-section">
    <div class="shop-container max-w-md shop-stack-block">
      <template v-if="!failed">
        <div class="flex flex-col items-center gap-4 py-12 text-center">
          <Icon name="lucide:loader-circle" :size="32" class="animate-spin text-muted-foreground" />
          <p class="shop-body text-muted-foreground">{{ bridgeMessage }}</p>
          <!-- O access link também é porta de entrada: a mesma declaração de
               maioridade + Termos das outras portas. A troca do link carimba. -->
          <p class="shop-meta" data-login-adult-declaration>
            {{ LOGIN_ADULT_DECLARATION_LEAD }} <NuxtLink to="/termos" class="underline underline-offset-2 hover:text-foreground">{{ LOGIN_TERMS_LINK_LABEL }}</NuxtLink>.
          </p>
        </div>
      </template>

      <UiAlert v-else variant="warning" icon="lucide:link-2-off">
        <UiAlertTitle>Não conseguimos abrir este link</UiAlertTitle>
        <UiAlertDescription>
          <div class="shop-stack-block">
            <p>O link pode ter expirado ou já ter sido usado. Entre para acompanhar seu pedido.</p>
            <div class="flex flex-col gap-2 sm:flex-row">
              <UiButton to="/entrar" icon="lucide:log-in">Entrar</UiButton>
              <UiButton to="/menu" variant="ghost" icon="lucide:utensils">Ver cardápio</UiButton>
            </div>
          </div>
        </UiAlertDescription>
      </UiAlert>
    </div>
  </main>
</template>
