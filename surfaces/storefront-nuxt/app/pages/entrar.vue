<script setup lang="ts">
import { LOCAL_PHONE_ERROR, LOGIN_ADULT_DECLARATION_LEAD, LOGIN_TERMS_LINK_LABEL, PENDING_CODE_STORAGE_KEY, WELCOME_PENDING_STORAGE_KEY, authErrorBelongsToPhoneField, authErrorKillsCode, authErrorOffersSupport, authErrorView, authStep, codeSentPrefix, otpValidUntilDisplay, pendingCodeFromCooldown, resendCooldown, resendWindowMs, restorePendingCode, welcomeNameFields, welcomeNameValue, type AuthErrorView, type PendingCode } from '~/presentation/auth'
import { authPhoneIsComplete, authPhonePayload, maskPhoneInput, phoneDisplay, type AuthDeliveryMethod, type AuthPhoneRegion } from '~/utils/authPhone'
import type { AuthSessionResponse, CopyEntryProjection, ShellResponse } from '~/types/shopman'
import type { WhatsappClaimResponse } from '~/composables/useWhatsappReturn'

interface RequestCodeResponse {
  ok: true
  phone: string
  delivery_method: string
  delivery_label: string
  dev_console_hint: boolean
  code_expires_at?: string
  resend_after_seconds?: number
}

interface VerifyResponse extends AuthSessionResponse {
  ok: true
  phone: string
}

const route = useRoute()
const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const session = useShopSession()
const phone = ref('')
const phoneRegion = ref<AuthPhoneRegion>('BR')
const requestedPhone = ref('')
// Login por WhatsApp: o start leve vive no PAI para pré-aquecer o deep link e o botão
// abrir o app num toque. ESTA aba entra sozinha (useWhatsappReturn): no celular, assim
// que a mensagem chega e a pessoa volta para cá (DEV-2026-112: o botão da resposta abre
// o navegador do WhatsApp, que não é este); no computador, depois do toque em "Liberar o
// Chrome no Windows" na resposta. Ver useWhatsappVerify e WhatsAppVerifyClaimView.
const {
  code: waCode,
  message: waMessage,
  deepLink: waDeepLink,
  waNumber: waNumber,
  status: waStatus,
  returnMode: waReturnMode,
  returnButton: waReturnButton,
  start: waStart,
  clear: waClear
} = useWhatsappVerify()
const {
  state: waReturnState,
  waiting: waWaiting,
  checking: waChecking,
  notArrived: waNotArrived,
  awaitingRelease: waAwaitingRelease,
  arm: waArm,
  stop: waStop,
  checkNow: waCheckNow
} = useWhatsappReturn(onWhatsappReturn)
// Entrada pela chave deste aparelho (passkey). Só aparece onde a chave MORA: o navegador
// lembra que ativou ou já entrou com ela (passkeyRememberedHere). Oferecer a todo mundo
// levaria quem nunca ativou a um diálogo do sistema vazio. Decide-se no cliente, depois
// de montar: no servidor não há navegador a perguntar.
const {
  signIn: passkeySignIn,
  busy: passkeyBusy,
  error: passkeyError,
  passkeySupported,
  passkeyRememberedHere
} = usePasskey()
const passkeyHere = ref(false)
const codeDigits = ref<number[]>([])
// Nasce VAZIO de propósito. Assumir 'WhatsApp' antes de o servidor dizer por
// onde mandou já escrevia o canal errado na tela; quando o rótulo não vem, a
// frase omite o canal em vez de chutar um.
const deliveryLabel = ref('')
const pending = ref(false)
const error = ref<AuthErrorView | null>(null)
// Ligado por padrão: a segunda visita não pede nada. A frase ao lado diz para usar só
// num dispositivo seu, e o switch continua ali para quem está num aparelho emprestado.
const trustedDevice = ref(true)
const devConsoleHint = ref(false)
const verified = ref(false)
// O gate de boas-vindas é SÓ o nome (`welcome_asks_name`). O convite de
// novidades não é passo do login: sobe como sheet na página de destino
// (MarketingPromptSheet), sem bloquear nada.
const welcomeNeeded = ref(false)
const welcomeName = ref('')
const lastSentAtMs = ref<number | null>(null)
const resendWindow = ref(resendWindowMs(null))
const lastDeliveryMethod = ref<AuthDeliveryMethod>('whatsapp')

const codeExpiresAt = ref('')
// Momento de feedback antes do redirect: aparelho reconhecido ou código confirmado.
const moment = ref<'none' | 'recognized' | 'confirmed'>('none')
const trustSaved = ref(false)
const nowMs = ref(0)
let clockTimer: ReturnType<typeof setInterval> | null = null

// O shell já busca e aplica esta projeção antes de montar a página. Reusar a mesma
// chave evita uma segunda home só para copy/config/sacola do login.
const { data: loginShell } = useNuxtData<ShellResponse>('shopman-shell')

const nextUrl = computed(() => safeInternalPath(route.query.next))
// Chegada pelo access link com boas-vindas pendentes (`/entrar?welcome=1`, vindo
// de a.vue): a sessão JÁ está autenticada — não há telefone nem código a pedir.
// Entramos direto no passo do nome, semeado pela sessão; o destino segue em `next`.
const welcomeRequested = computed(() => route.query.welcome != null)
if (import.meta.client && welcomeRequested.value && session.isAuthenticated.value && session.requiresWelcome.value) {
  enterWelcomeGateFromSession()
}
// Zero-telefone: por padrão não pedimos número. A identidade é quem ENVIA a mensagem
// no WhatsApp. O campo só aparece quando o cliente prefere o SMS (o único caminho que
// mira um número digitado). O deep link é pré-aquecido no mount.
const revealPhone = ref(false)
const step = computed(() => authStep({
  requestedPhone: requestedPhone.value,
  verified: verified.value,
  requiresWelcome: welcomeNeeded.value
}))
// Próximo foco: o passo É o foco da página. O bloco do passo (título + campos)
// se marca com `data-focus-target`; a cada troca de passo, o mecanismo leva o
// bloco à linha de foco e entrega o foco ao primeiro campo (`data-focus-control`)
// sem rolar — no celular o teclado abre com o título no lugar, não empurrado
// para fora da tela.
const { reveal } = useNextFocus(step)
const code = computed(() => codeDigits.value.join('').slice(0, 6))
// Android: o Chrome entrega o código do SMS (WebOTP) enquanto a etapa do código está na
// tela; os 6 dígitos completos disparam a confirmação automática, como ao colar.
const { listen: listenSmsCode } = useWebOtp(
  computed(() => step.value === 'code'),
  (smsCode) => { codeDigits.value = smsCode.split('').map(Number) }
)
const canVerifyCode = computed(() => code.value.length === 6 && !pending.value)
const authCopy = computed(() => loginShell.value?.shell.auth_copy || null)
// DDD padrão da loja (config): assume-se quando o cliente entra sem DDD, para o
// telefone ser guardado no formato certo (e não virar "(55) …" depois).
const defaultDdd = computed(() => loginShell.value?.shell.public_config?.default_ddd || '')
// Volta do checkout: o gate manda `next=/finalizar`; o backend usa `/checkout`. Cobre os dois.
const isCheckoutReturn = computed(() => /checkout|finalizar/.test(nextUrl.value))
// Omotenashi aqui precisa ser factual: `next=/finalizar` não prova que existe sacola.
// Só a projeção canônica do carrinho autoriza copy de "sacola guardada".
// ⚠️ Na navegação pelo cliente vale a sacola VIVA (useCartState, a mesma do cabeçalho),
// nunca a do shell: o `shopman-shell` é o cache da primeira carga, e quem pôs o item
// depois chegava da sacola com 1 item e lia a frase neutra (#3271). Na carga pelo
// servidor o shell é desta requisição, e o app.vue não semeia a sacola nas rotas de
// login: o servidor e a hidratação leem o shell (a mesma resposta dos dois lados), e,
// montada a página, a sacola é relida e passa a valer a viva.
const nuxtApp = useNuxtApp()
const { cart: liveCart, refreshCart } = useCartState()
const cartFromShell = ref(import.meta.server || nuxtApp.isHydrating)
const cartHasItems = computed(() => {
  const cart = cartFromShell.value ? loginShell.value?.cart : liveCart.value
  return Boolean(cart && cart.items_count > 0 && !cart.is_empty)
})
// ⚠️ A copy da sacola pergunta pela SACOLA, não pela rota. Ela era
// `isCheckoutReturn && cartHasItems`, e `isCheckoutReturn` só é verdade quando o
// `next` traz /checkout ou /finalizar. Quem entrava pelo cabeçalho ou pelo menu
// com a sacola cheia — o caminho mais comum — nunca lia "Sua sacola está
// guardada", e a tela ficava com a voz genérica de quem chega sem nada na mão.
// Origem de navegação não é contexto; sacola com itens é.
const hasCartToKeep = computed(() => cartHasItems.value)

const codeSentLine = computed(() => codeSentPrefix(deliveryLabel.value))
// Telefone inválido aparece sob o campo, enquanto o formulário do SMS está aberto.
const phoneErrorInline = computed(() => authErrorBelongsToPhoneField(error.value) && step.value === 'phone' && revealPhone.value)
const stepTitle = computed(() => {
  if (step.value === 'phone') return copyTitle(authCopy.value?.phone_heading, 'Entre pelo WhatsApp')
  if (step.value === 'code') return copyTitle(authCopy.value?.code_heading, 'Informe o código')
  return copyTitle(authCopy.value?.name_heading, 'Como podemos te chamar?')
})
const stepDescription = computed(() => {
  if (step.value === 'phone') {
    // Vindo do checkout com sacola real: a sacola é o que importa dizer. Sem itens,
    // a copy fica neutra; origem/rota não pode virar contexto inventado.
    if (hasCartToKeep.value) return copyMessage(authCopy.value?.wa_cart_kept, 'Sua sacola está guardada.')
    if (route.query.motivo === 'favorito') return 'Entre para guardar seus favoritos.'
    if (isCheckoutReturn.value) return copyMessage(authCopy.value?.phone_subtitle, 'Sem senha, rápido e seguro.')
    return ''
  }
  if (step.value === 'code') return copyMessage(authCopy.value?.code_help, 'Você pode colar o código. Ao completar, a confirmação é automática.')
  return copyMessage(authCopy.value?.name_subtitle, 'Pode ser só o primeiro nome ou um apelido.')
})
// O porquê, os passos e a espera alimentam o WhatsappVerifyPanel (configuráveis no
// Admin). Respondem às duas queixas de quem chega pelo site: "pra que eu tenho que
// fazer isso?" e "o que eu tenho que fazer?".
const waWhy = computed(() => copyMessage(authCopy.value?.wa_why, 'Sem senha e sem código. A mensagem pronta confirma que o número é seu.'))
// No celular a mensagem que chega já é a prova: basta voltar para cá. No computador, a
// resposta traz "Liberar o Chrome", e a tela o chama pelo mesmo nome (`{button}`).
const waSameDevice = computed(() => waReturnMode.value !== 'other_device')
const waButton = computed(() => waReturnButton.value || 'Liberar o computador')
const withButton = (text: string) => text.replaceAll('{button}', waButton.value)
const waSteps = computed(() => withButton(waSameDevice.value
  ? copyMessage(
    authCopy.value?.wa_steps_phone,
    'Toque em “Abrir o WhatsApp”\nEnvie a mensagem que já está pronta\nVolte para esta tela. Ela entra sozinha'
  )
  : copyMessage(
    authCopy.value?.wa_steps,
    'Toque em “Abrir o WhatsApp”\nEnvie a mensagem que já está pronta\nNa resposta, toque em “{button}”'
  )).split('\n').map(step => step.trim()).filter(Boolean))
const waWaitingCopy = computed(() => waSameDevice.value
  ? authCopy.value?.wa_waiting_phone
  : authCopy.value?.wa_waiting)
const waWaitingTitle = computed(() => copyTitle(waWaitingCopy.value, 'Mensagem enviada?'))
const waWaitingMessage = computed(() => withButton(copyMessage(
  waWaitingCopy.value,
  waSameDevice.value
    ? 'Volte para esta tela depois de enviar. Ela entra sozinha, assim que a mensagem chegar.'
    : 'Na resposta do WhatsApp, toque em “{button}”. Esta tela entra logo depois.'
)))
// A mensagem chegou e falta o toque no botão da resposta (só no computador, #3271).
const waArrivedMessage = computed(() => withButton('Agora, na resposta do WhatsApp, toque em “{button}”. Esta tela entra logo depois.'))
const waManualTitle = computed(() => copyTitle(authCopy.value?.wa_manual_title, 'O WhatsApp não abriu?'))
const waManualIntro = computed(() => copyMessage(authCopy.value?.wa_manual_intro, 'Mande a mensagem abaixo para {phone} no WhatsApp.'))
const supportUrl = computed(() => withWhatsAppText(
  loginShell.value?.shell.public_config.whatsapp_url || '',
  hasCartToKeep.value ? 'Quero finalizar meu pedido' : 'Quero entrar na loja'
))
// A ajuda só aparece esperando algo: o código do SMS ou a volta do WhatsApp. Cada
// espera tem a sua pergunta — no WhatsApp quem envia é a pessoa, não a loja.
// Com a mensagem já recebida (falta o toque em "Liberar", #3271), "Enviou e nada
// aconteceu?" desmentiria o "Sua mensagem chegou" logo acima: o que pode faltar é a
// resposta da loja no WhatsApp.
const supportHeading = computed(() => {
  if (step.value === 'code') return 'O código não chegou?'
  if (waAwaitingRelease.value) return 'Não recebeu a resposta no WhatsApp?'
  return 'Enviou e nada aconteceu?'
})
const phonePlaceholder = computed(() => phoneRegion.value === 'INTL' ? '+1 202 555 1234' : '(43) 98123-4567')
const phoneAutocomplete = computed(() => phoneRegion.value === 'INTL' ? 'tel' : 'tel-national')
const phoneInputMode = computed(() => phoneRegion.value === 'INTL' ? 'tel' : 'numeric')
const regionToggleLabel = computed(() => phoneRegion.value === 'INTL' ? 'Usar número do Brasil' : 'Usar número internacional')
const resendState = computed(() => resendCooldown(lastSentAtMs.value, nowMs.value, resendWindow.value))
const codeValidUntil = computed(() => otpValidUntilDisplay(codeExpiresAt.value))
const requestedPhoneDisplay = computed(() => phoneDisplay(requestedPhone.value))
const canContinueWelcome = computed(() => !!welcomeNameValue(welcomeName.value) && !pending.value)
// Saudação personalizada de retorno: "Que bom te ver de novo, {primeiro nome}!" quando
// já sabemos o nome (recorrente); sem nome, cai em "Que bom te ver de novo!". Voz
// neutra: a loja não presume o gênero de quem entra (DEV-2026-085). O dado vem
// da própria resposta de auth (customer_name → session.customerName).
const greetName = computed(() => (session.customerName.value || '').trim().split(/\s+/)[0] || '')
const momentTitle = computed(() => {
  const base = copyTitle(authCopy.value?.auth_confirmed, 'Que bom te ver de novo')
  return greetName.value ? `${base}, ${greetName.value}!` : `${base}!`
})
const momentMessage = computed(() => moment.value === 'recognized'
  ? copyMessage(authCopy.value?.device_trust_redirecting, 'Aparelho reconhecido. Entrando automaticamente…')
  : copyMessage(authCopy.value?.auth_confirmed, 'Identidade confirmada')
)
const momentSavedNote = computed(() => moment.value === 'confirmed' && trustSaved.value
  ? copyMessage(authCopy.value?.device_trust_saved, 'Aparelho salvo. Cada entrada renova o prazo.')
  : ''
)

// Carga pelo servidor: a sacola é relida depois de montar e passa a valer a viva (o
// cabeçalho ganha a mesma). Sem resposta, fica a do shell, que é desta carga.
onMounted(() => {
  if (!cartFromShell.value) return
  void refreshCart().then(() => { cartFromShell.value = false }).catch(() => null) // silêncio-deliberado: sem resposta, vale a sacola do shell, que é desta carga
})

onMounted(async () => {
  nowMs.value = Date.now()
  clockTimer = setInterval(() => { nowMs.value = Date.now() }, 1000)
  passkeyHere.value = passkeySupported() && passkeyRememberedHere()
  // Pré-aquece o deep link (zero-telefone) para o CTA abrir o WhatsApp num toque.
  if (import.meta.client && waReturnState.value === 'idle') void waStart(nextUrl.value)
  // Passo do nome aberto já no setup (access link): não houve troca de passo, e
  // na montagem o mecanismo só se move se o bloco estiver fora da vista. Mas
  // quem chega aqui ENTROU num passo cuja próxima ação é digitar o nome — o
  // campo recebe o foco como em qualquer outra troca.
  if (step.value === 'welcome') reveal('welcome')
  // `?welcome=1` numa CARGA NOVA (ex.: travessia de navegador), ou o recarregar
  // de quem estava no passo do nome (beta 06/11, SMS-16): o estado do cliente
  // nasce vazio e só o cookie sabe se há sessão. Perguntamos ao servidor antes
  // de mostrar o passo de telefone a quem já entrou.
  const welcomeWasPending = readStored(WELCOME_PENDING_STORAGE_KEY) != null
  if ((welcomeRequested.value || welcomeWasPending) && !welcomeNeeded.value) {
    const auth = await $fetch<AuthSessionResponse>(apiPath('/api/auth/session/'), {
      credentials: 'include'
    }).catch(() => null) // silêncio-deliberado: sem resposta, a tela mostra o passo do telefone
    if (auth?.is_authenticated) {
      session.setFromAuthSession(auth)
      if (auth.requires_welcome) {
        enterWelcomeGateFromSession()
        return
      }
      // Autenticado e sem nada a confirmar: o passo do nome já não vale.
      forgetStored(WELCOME_PENDING_STORAGE_KEY)
      // Só o convite (`?welcome=1`) segue direto ao destino. A marca sozinha pode
      // ser de outra visita (o nome veio depois, pelo checkout), e quem chega
      // logado direto em /entrar quer ver o login.
      if (welcomeRequested.value) {
        await navigateTo(nextUrl.value)
        return
      }
    }
    forgetStored(WELCOME_PENDING_STORAGE_KEY)
  }
  // O código pedido antes do recarregamento ainda vale: a página volta ao passo
  // de digitá-lo, com o "Reenviar" no relógio de antes (beta 06/11, SMS-08).
  if (step.value === 'phone') {
    const pending = restorePendingCode(readStored(PENDING_CODE_STORAGE_KEY), Date.now())
    if (pending) applyPendingCode(pending)
    else forgetStored(PENDING_CODE_STORAGE_KEY)
  }
})

// sessionStorage pode faltar (aba privada, cota, SSR): sem ele a página só
// perde a memória entre recarregamentos, como antes.
function readStored (key: string): string | null {
  if (!import.meta.client) return null
  try {
    return window.sessionStorage.getItem(key)
  } catch {
    // silêncio-deliberado: storage negado, a página só perde a memória entre recarregamentos
    return null
  }
}

function writeStored (key: string, value: string) {
  if (!import.meta.client) return
  try {
    window.sessionStorage.setItem(key, value)
  } catch {
    // silêncio-deliberado: sem armazenamento, o passo vive só na memória da página.
  }
}

function forgetStored (key: string) {
  if (!import.meta.client) return
  try {
    window.sessionStorage.removeItem(key)
  } catch {
    // silêncio-deliberado: nada guardado, nada a esquecer.
  }
}

onBeforeUnmount(() => {
  if (clockTimer) clearInterval(clockTimer)
})

// Confirmação automática ao completar os 6 dígitos (o copy do servidor promete).
watch(code, value => {
  if (value.length === 6 && step.value === 'code' && !pending.value) verifyCode()
})

function copyTitle (entry: CopyEntryProjection | null | undefined, fallback: string) {
  return entry?.title?.trim() || fallback
}

function copyMessage (entry: CopyEntryProjection | null | undefined, fallback: string) {
  return entry?.message?.trim() || fallback
}

function syncPhoneFromInput (event: Event) {
  const input = event.target as HTMLInputElement | null
  if (!input) return
  const masked = maskPhoneInput(input.value, phoneRegion.value)
  phone.value = masked
  if (input.value !== masked) input.value = masked
  // Corrigiu o número: o aviso de telefone inválido sai junto (beta 05/11, LOJA-04).
  if (authErrorBelongsToPhoneField(error.value)) error.value = null
}

function phoneValueFromEvent (event?: Event) {
  const target = event?.currentTarget instanceof HTMLFormElement
    ? event.currentTarget
    : (event?.currentTarget as HTMLElement | null)?.closest('form')
  const field = target?.elements.namedItem('phone') as HTMLInputElement | null
  return field?.value?.trim() || ''
}

function syncPhoneFromEvent (event?: Event) {
  const visiblePhone = phoneValueFromEvent(event)
  if (visiblePhone && visiblePhone !== phone.value) {
    phone.value = visiblePhone
  }
}

function togglePhoneRegion () {
  phoneRegion.value = phoneRegion.value === 'INTL' ? 'BR' : 'INTL'
  phone.value = ''
  error.value = null
}

function fetchErrorView (e: unknown, fallback: string, fallbackField?: string): AuthErrorView {
  const { status, data } = httpError(e)
  return authErrorView({
    status,
    detail: typeof data?.detail === 'string' ? data.detail : null,
    field: (typeof data?.field === 'string' && data.field) || fallbackField || null,
    errorCode: typeof data?.error_code === 'string' ? data.error_code : null
  }, fallback)
}

function applyCodeDelivery (response: RequestCodeResponse, method: AuthDeliveryMethod) {
  devConsoleHint.value = !!response.dev_console_hint
  applyPendingCode({
    phone: response.phone,
    deliveryMethod: method,
    deliveryLabel: response.delivery_label,
    codeExpiresAt: response.code_expires_at || '',
    lastSentAtMs: Date.now(),
    resendWindowMs: resendWindowMs(response.resend_after_seconds)
  })
}

// Põe a página no passo do código e guarda o envio para o recarregamento.
function applyPendingCode (pending: PendingCode) {
  requestedPhone.value = pending.phone
  deliveryLabel.value = pending.deliveryLabel
  codeExpiresAt.value = pending.codeExpiresAt
  lastDeliveryMethod.value = pending.deliveryMethod === 'sms' ? 'sms' : 'whatsapp'
  resendWindow.value = pending.resendWindowMs
  lastSentAtMs.value = pending.lastSentAtMs
  if (pending.codeExpiresAt) writeStored(PENDING_CODE_STORAGE_KEY, JSON.stringify(pending))
}

// O servidor recusou um envio novo porque o último é recente. Se aquele código
// ainda vale, a página vai ao passo de digitá-lo; o aviso diz quanto falta.
function applyCooldown (e: unknown): boolean {
  const pending = pendingCodeFromCooldown(httpError(e).data, Date.now())
  if (!pending) return false
  applyPendingCode(pending)
  return true
}

async function celebrateAndGo (kind: 'recognized' | 'confirmed') {
  moment.value = kind
  await new Promise(resolve => setTimeout(resolve, 1400))
  await navigateTo(nextUrl.value)
}

// A pessoa tocou no botão: esta aba passa a esperar a MESMA mensagem. Não trocamos
// o NB em andamento; "Abrir de novo" continua levando ao contexto que ela iniciou.
function onWhatsappOpened () {
  waArm()
}

async function restartWhatsapp () {
  waStop()
  await waStart(nextUrl.value)
}

async function revealSms () {
  revealPhone.value = true
  await nextTick()
  reveal('phone')
}

// A mensagem chegou e esta aba entrou (o servidor já trocou o link por sessão e
// lembrou o dispositivo). Mesmo fim do código por SMS: nome, se faltar; senão, festa.
async function onWhatsappReturn (response: WhatsappClaimResponse) {
  waClear()
  session.setFromAuthSession(response)
  error.value = null
  verified.value = true
  trustSaved.value = !!response.device_trusted
  if (response.requires_welcome) {
    enterWelcomeGate(response as AuthSessionResponse)
    return
  }
  await celebrateAndGo('confirmed')
}

// A chave assinou e o servidor abriu a sessão com identidade forte. Mesmo fim das outras
// portas: nome, se faltar (o passo troca e o próximo foco leva ao campo); senão, a festa
// do aparelho reconhecido. Cancelar não é erro: a tela fica como estava, WhatsApp abaixo.
async function enterWithPasskey () {
  if (passkeyBusy.value || pending.value) return
  error.value = null
  const response = await passkeySignIn()
  if (!response) {
    if (passkeyError.value) error.value = authErrorView({}, passkeyError.value)
    return
  }
  waStop()
  waClear()
  verified.value = true
  if (response.requires_welcome) {
    enterWelcomeGate(response)
    return
  }
  await celebrateAndGo('recognized')
}

function enterWelcomeGate (sessionResponse: AuthSessionResponse) {
  writeStored(WELCOME_PENDING_STORAGE_KEY, '1')
  welcomeNeeded.value = true
  welcomeName.value = sessionResponse.welcome_suggested_name?.trim() || ''
}

// Welcome gate a partir da SESSÃO (não de uma resposta de verificação): quem
// chega já autenticado pelo access link pula telefone e código — `verified`
// vira true para a máquina de passos aterrissar direto em 'welcome'.
function enterWelcomeGateFromSession () {
  writeStored(WELCOME_PENDING_STORAGE_KEY, '1')
  verified.value = true
  welcomeNeeded.value = true
  welcomeName.value = (session.welcomeSuggestedName.value || '').trim()
}

async function requestCode (method: AuthDeliveryMethod = 'whatsapp', event?: Event) {
  syncPhoneFromEvent(event)
  if (!authPhoneIsComplete(phone.value, phoneRegion.value, defaultDdd.value)) {
    error.value = authErrorView({ field: 'phone' }, LOCAL_PHONE_ERROR)
    return
  }
  pending.value = true
  error.value = null
  codeDigits.value = []
  devConsoleHint.value = false
  try {
    const devicePayload = authPhonePayload(phone.value, phoneRegion.value, undefined, defaultDdd.value)
    const trusted = await $fetch<VerifyResponse & { trusted?: boolean }>(apiPath('/api/auth/device-check/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: devicePayload
    }).catch(() => null) // silêncio-deliberado: sem a conferência do aparelho salvo, a entrada segue pelo código
    if (trusted?.trusted) {
      session.setFromAuthSession(trusted)
      requestedPhone.value = trusted.phone
      verified.value = true
      if (trusted.requires_welcome) {
        enterWelcomeGate(trusted)
        return
      }
      await celebrateAndGo('recognized')
      return
    }

    const requestPayload = authPhonePayload(phone.value, phoneRegion.value, method, defaultDdd.value)
    const response = await $fetch<RequestCodeResponse>(apiPath('/api/auth/request-code/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: requestPayload
    })
    applyCodeDelivery(response, method)
  } catch (e) {
    applyCooldown(e)
    error.value = fetchErrorView(e, 'Não foi possível enviar o código.')
  } finally {
    pending.value = false
  }
}

async function resendCode () {
  if (!resendState.value.ready || pending.value) return
  pending.value = true
  error.value = null
  codeDigits.value = []
  try {
    const payload = authPhonePayload(requestedPhone.value, phoneRegion.value, lastDeliveryMethod.value, defaultDdd.value)
    const response = await $fetch<RequestCodeResponse>(apiPath('/api/auth/request-code/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: payload
    })
    applyCodeDelivery(response, lastDeliveryMethod.value)
    // O SMS novo traz outro código: a espera recomeça por ele.
    void listenSmsCode()
    if (import.meta.client) useSonner.success('Enviamos um novo código.')
  } catch (e) {
    applyCooldown(e)
    error.value = fetchErrorView(e, 'Não foi possível reenviar o código.')
  } finally {
    pending.value = false
  }
}

async function verifyCode () {
  if (pending.value) return  // guarda contra duplo submit (auto-watch + submit manual)
  if (code.value.length !== 6) {
    error.value = authErrorView({ field: 'code' }, 'Informe os 6 dígitos do código.')
    return
  }
  pending.value = true
  error.value = null
  try {
    const response = await $fetch<VerifyResponse>(apiPath('/api/auth/verify-code/'), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { phone: requestedPhone.value, code: code.value }
    })
    session.setFromAuthSession(response)
    forgetStored(PENDING_CODE_STORAGE_KEY)
    if (trustedDevice.value) {
      const trustResponse = await $fetch<{ trusted?: boolean }>(apiPath('/api/auth/trust-device/'), {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include',
        body: { trust: true }
      }).catch(() => null) // silêncio-deliberado: sem salvar, a tela não diz "Aparelho salvo" e a próxima entrada pede código
      trustSaved.value = !!trustResponse?.trusted
    }
    devConsoleHint.value = false
    verified.value = true
    if (response.requires_welcome) {
      enterWelcomeGate(response)
      return
    }
    await celebrateAndGo('confirmed')
  } catch (e) {
    error.value = fetchErrorView(e, 'Código inválido ou expirado.', 'code')
    // Os dígitos errados não ficam no campo: o próximo palpite começa limpo.
    codeDigits.value = []
    if (authErrorKillsCode(error.value)) {
      // O código morreu (venceu ou acabaram as tentativas): sai a validade que
      // a tela ainda mostrava e o "Reenviar" libera já. O servidor não cobra
      // espera de um código morto por tentativas (beta 06/11, SMS-07).
      codeExpiresAt.value = ''
      lastSentAtMs.value = null
      forgetStored(PENDING_CODE_STORAGE_KEY)
    }
  } finally {
    pending.value = false
  }
}

async function submitWelcome () {
  const name = welcomeNameValue(welcomeName.value)
  if (pending.value || !name) return
  pending.value = true
  error.value = null
  try {
    await $fetch(apiPath('/api/v1/account/profile/'), {
      method: 'PATCH',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: welcomeNameFields(name)
    })
    session.setIdentity({ name, requiresWelcome: false })
    forgetStored(WELCOME_PENDING_STORAGE_KEY)
    await navigateTo(nextUrl.value)
  } catch (e) {
    error.value = fetchErrorView(e, 'Não foi possível salvar seu nome.')
  } finally {
    pending.value = false
  }
}

// "Deixar para depois": o nome fica para outra hora; o gate não prende ninguém.
async function skipWelcome () {
  forgetStored(WELCOME_PENDING_STORAGE_KEY)
  session.setIdentity({ requiresWelcome: false })
  await navigateTo(nextUrl.value)
}

function returnToPhoneStep () {
  forgetStored(PENDING_CODE_STORAGE_KEY)
  requestedPhone.value = ''
  codeDigits.value = []
  error.value = null
  devConsoleHint.value = false
  codeExpiresAt.value = ''
}

useSeoMeta({
  title: 'Entrar'
})
</script>

<template>
  <main class="shop-section shop-bottom-safe">
    <div class="shop-container">
      <div class="mx-auto max-w-md shop-stack-block">
        <div v-if="moment !== 'none'" class="py-10 text-center" data-login-moment>
          <!-- Anel girando ao redor do check: sinaliza que estamos te levando. -->
          <div class="relative mx-auto size-14">
            <div class="absolute inset-0 rounded-full border-2 border-foreground/15 border-t-foreground animate-spin" aria-hidden="true" />
            <div class="absolute inset-1.5 flex items-center justify-center rounded-full bg-foreground text-background">
              <Icon name="lucide:check" class="size-6" />
            </div>
          </div>
          <h1 class="mt-4 shop-title">{{ momentTitle }}</h1>
          <p class="mt-2 shop-muted" aria-live="polite">{{ momentMessage }}</p>
          <p v-if="momentSavedNote" class="mt-1 shop-meta">{{ momentSavedNote }}</p>
        </div>

        <template v-else>
        <!-- Bloco de foco do passo (useNextFocus): o título viaja junto com os
             campos. `data-focus-target` aplica a régua única do Storefront —
             exatamente a base visual da navbar (4rem + fio Brass de 6px).
             O respiro entre o cabeçalho e o título é do BLOCO, como no checkout
             (o passo tem py-4): `-mt-4 pt-4` põe 16px acima do título sem mexer
             no lugar dele na página parada. Sem isso o título encostava no fio. -->
        <section :data-focus-target="step" class="shop-stack-block -mt-4 pt-4 outline-none" tabindex="-1">
        <header>
          <h1 class="shop-title">{{ stepTitle }}</h1>
          <p v-if="stepDescription" class="mt-2 shop-muted">{{ stepDescription }}</p>
        </header>

        <UiAlert v-if="error && error.kind === 'rate_limit'" id="login-error" role="alert" icon="lucide:clock" variant="warning">
          <UiAlertTitle>{{ error.title }}</UiAlertTitle>
          <UiAlertDescription>{{ error.message }}</UiAlertDescription>
        </UiAlert>
        <UiAlert v-else-if="error && !phoneErrorInline" id="login-error" role="alert" variant="destructive">
          <UiAlertTitle>{{ error.title }}</UiAlertTitle>
          <UiAlertDescription>{{ error.message }}</UiAlertDescription>
          <!-- O código estava certo e a saída é falar com a loja: o botão mora no
               próprio aviso, não no rodapé da página (beta 05/11, LOJA-03). -->
          <UiButton
            v-if="authErrorOffersSupport(error) && supportUrl"
            :href="supportUrl"
            target="_blank"
            rel="noopener"
            variant="outline"
            icon="lucide:message-circle"
            class="mt-3"
            data-login-error-support
          >
            Falar com a loja
          </UiButton>
        </UiAlert>

        <div v-if="step === 'phone'" class="shop-stack-block">
          <!-- A chave deste aparelho, quando ela mora aqui: um toque e a confirmação do
               próprio aparelho, sem mensagem nem código. Vem antes do WhatsApp porque é o
               caminho mais curto; o WhatsApp continua logo abaixo para quem preferir. Some
               enquanto a tela espera a volta do WhatsApp: ali o foco é a mensagem. -->
          <UiButton
            v-if="passkeyHere && !waWaiting"
            type="button"
            variant="outline"
            size="lg"
            icon="lucide:key-round"
            class="w-full justify-center"
            :loading="passkeyBusy"
            data-login-passkey
            @click="enterWithPasskey"
          >
            Entrar com a chave deste aparelho
          </UiButton>

          <!-- Um caminho na frente: o porquê, três passos e um botão. Depois do toque,
               a mesma área vira a espera, e o plano B (envio manual) mora lá. -->
          <WhatsappVerifyPanel
            :deep-link="waDeepLink"
            :code="waCode"
            :message="waMessage"
            :wa-number="waNumber"
            :status="waStatus"
            :waiting="waWaiting"
            :return-state="waReturnState"
            :checking="waChecking"
            :not-arrived="waNotArrived"
            :awaiting-release="waAwaitingRelease"
            :arrived-message="waArrivedMessage"
            :why="waWhy"
            :steps="waSteps"
            :cta-label="copyTitle(authCopy?.phone_cta_wa, 'Abrir o WhatsApp')"
            :waiting-title="waWaitingTitle"
            :waiting-message="waWaitingMessage"
            :manual-title="waManualTitle"
            :manual-intro="waManualIntro"
            @regenerate="restartWhatsapp"
            @used="onWhatsappOpened"
            @check="waCheckNow"
            @use-sms="revealSms"
          />

          <!-- O SMS é a alternativa aceitável, não a porta da frente: um link discreto
               que nomeia o que entrega. Abre o mesmo formulário de sempre. -->
          <UiButton
            v-if="!revealPhone"
            type="button"
            variant="link"
            size="sm"
            class="mx-auto h-auto px-0 text-muted-foreground hover:text-foreground"
            icon="lucide:smartphone"
            data-login-sms-door
            @click="revealSms"
          >
            Prefere receber um código por SMS?
          </UiButton>

          <form v-else class="shop-surface-faubourg shop-stack-block rounded-lg border p-4" data-login-sms-form @submit.prevent="requestCode('sms', $event)">
            <UiField>
              <div class="flex items-center justify-between gap-3">
                <UiFieldLabel for="login-phone">Telefone</UiFieldLabel>
                <UiButton
                  type="button"
                  variant="link"
                  size="sm"
                  class="h-auto px-0 text-xs"
                  @click="togglePhoneRegion"
                >
                  {{ regionToggleLabel }}
                </UiButton>
              </div>
              <UiInputGroup class="bg-card">
                <UiInputGroupAddon align="inline-start">
                  <span v-if="phoneRegion === 'BR'" class="font-semibold">+55</span>
                  <Icon v-else name="lucide:globe-2" />
                </UiInputGroupAddon>
                <UiInputGroupInput
                  id="login-phone"
                  v-model="phone"
                  name="phone"
                  type="tel"
                  :inputmode="phoneInputMode"
                  :autocomplete="phoneAutocomplete"
                  :placeholder="phonePlaceholder"
                  :maxlength="phoneRegion === 'INTL' ? 24 : 16"
                  :aria-invalid="phoneErrorInline || undefined"
                  :aria-describedby="phoneErrorInline ? 'login-phone-error' : undefined"
                  data-focus-control
                  @input="syncPhoneFromInput"
                />
              </UiInputGroup>
              <UiFieldError v-if="phoneErrorInline && error" id="login-phone-error" data-login-phone-error :errors="[error.message]" />
              <UiFieldDescription v-else>Vamos enviar um código por SMS para este número.</UiFieldDescription>
            </UiField>

            <div class="grid gap-3">
              <UiButton type="submit" size="lg" :loading="pending" icon="lucide:smartphone" class="w-full justify-center">
                {{ copyTitle(authCopy?.phone_cta_sms, 'Receber por SMS') }}
              </UiButton>
              <UiButton
                type="button"
                variant="ghost"
                size="sm"
                class="w-full justify-center text-muted-foreground hover:text-foreground"
                icon="lucide:arrow-left"
                @click="revealPhone = false"
              >
                Voltar
              </UiButton>
            </div>
          </form>
        </div>

        <form v-else-if="step === 'code'" class="shop-stack-block" @submit.prevent="verifyCode">
          <p class="shop-body">
            {{ codeSentLine }}
            <span class="whitespace-nowrap font-semibold tabular-nums">{{ requestedPhoneDisplay }}</span>.
          </p>

          <UiAlert v-if="devConsoleHint" variant="warning">
            <UiAlertTitle>Código no terminal local</UiAlertTitle>
            <UiAlertDescription>Leia o código no terminal onde o projeto está rodando.</UiAlertDescription>
          </UiAlert>

          <UiField class="rounded-lg border bg-card p-4">
            <UiFieldLabel>Código de 6 dígitos</UiFieldLabel>
            <UiPinInput
              v-model="codeDigits"
              :input-count="6"
              type="number"
              otp
              :aria-invalid="!!error"
              :aria-describedby="error ? 'login-error' : undefined"
              class="justify-between sm:justify-start"
            />
            <UiFieldDescription v-if="codeValidUntil">
              Vale até {{ codeValidUntil }}.
            </UiFieldDescription>
          </UiField>

          <div class="flex flex-wrap items-center gap-x-4 gap-y-2" data-login-resend>
            <UiButton
              type="button"
              variant="ghost"
              size="sm"
              class="-ml-2 text-muted-foreground hover:text-foreground"
              icon="lucide:rotate-cw"
              :disabled="!resendState.ready || pending"
              @click="resendCode"
            >
              {{ resendState.ready ? 'Reenviar código' : `Reenviar em ${resendState.remainingSeconds}s` }}
            </UiButton>
            <UiButton
              type="button"
              variant="ghost"
              size="sm"
              class="text-muted-foreground hover:text-foreground"
              @click="returnToPhoneStep"
            >
              {{ copyTitle(authCopy?.change_phone_cta, 'Trocar telefone') }}
            </UiButton>
          </div>

          <UiFieldLabel for="trusted-device" class="w-full">
            <div class="-mx-4 flex w-full items-center gap-4 border-y px-4 py-3 sm:mx-0 sm:px-0" data-login-trust>
              <div class="min-w-0 flex-1">
                <p class="shop-body font-semibold">{{ copyTitle(authCopy?.device_trust_prompt, 'Salvar este aparelho?') }}</p>
                <p class="mt-0.5 shop-meta">{{ copyMessage(authCopy?.device_trust_prompt, 'Use só em um aparelho seu. Nas próximas entradas, você entra sem código.') }}</p>
              </div>
              <UiSwitch id="trusted-device" v-model="trustedDevice" />
            </div>
          </UiFieldLabel>

          <UiButton type="submit" size="lg" :loading="pending" :disabled="!canVerifyCode" icon="lucide:check" class="w-full justify-center">
            Entrar
          </UiButton>
        </form>

        <!-- Boas-vindas = SÓ o nome. O convite de novidades não mora aqui: sobe
             como sheet na página de destino (MarketingPromptSheet). -->
        <form v-else class="shop-stack-block" data-login-welcome @submit.prevent="submitWelcome">
          <UiField class="rounded-lg border bg-card p-4">
            <UiFieldLabel for="welcome-name">Nome</UiFieldLabel>
            <UiInput
              id="welcome-name"
              v-model="welcomeName"
              name="welcome-name"
              autocomplete="given-name"
              placeholder="Primeiro nome ou apelido"
              data-focus-control
            />
          </UiField>

          <div class="grid gap-3">
            <UiButton type="submit" size="lg" :loading="pending" :disabled="!canContinueWelcome" icon="lucide:check" class="w-full justify-center">
              {{ copyTitle(authCopy?.name_cta, 'Continuar') }}
            </UiButton>
            <UiButton type="button" variant="ghost" class="w-full justify-center" @click="skipWelcome">
              Deixar para depois
            </UiButton>
          </div>
        </form>
        </section>

        <p v-if="step !== 'welcome'" class="shop-meta">
          {{ copyMessage(authCopy?.terms_note, 'Usamos seu telefone para autenticar a entrada. Seus dados não são compartilhados.') }}
        </p>
        <!-- A declaração de maioridade + Termos, em TODO passo de entrada (telefone,
             código, aparelho reconhecido). Frase FIXA, fora da copy configurável:
             a autenticação carimba o cadastro, e a versão carimbada representa
             exatamente esta frase. -->
        <p v-if="step !== 'welcome'" class="shop-meta" data-login-adult-declaration>
          {{ LOGIN_ADULT_DECLARATION_LEAD }} <NuxtLink to="/termos" class="underline underline-offset-2 hover:text-foreground">{{ LOGIN_TERMS_LINK_LABEL }}</NuxtLink>.
        </p>

        <!-- AJUDA = cartão TRANSPARENTE (dono, 23/09): contorno, raio e respiro de
             cartão, sem fundo — é a saída de emergência, não um caminho de entrada,
             e por isso não compete em cor com os dois cartões de cima. É bloco de
             chamada: título, frase e botão centrados. -->
        <!-- Ajuda só onde alguém pode estar travado: esperando a mensagem ou o código.
             Na primeira tela ela era mais uma coisa a entender antes do botão. -->
        <!-- Com o conflito de identidade o botão já está no aviso de cima: o cartão
             repetiria "Falar com a loja" duas vezes na mesma tela. -->
        <div v-if="supportUrl && (step === 'code' || waWaiting) && !authErrorOffersSupport(error)" class="rounded-lg border bg-transparent p-4 text-center" data-login-support>
          <p class="shop-item-title font-semibold">{{ supportHeading }}</p>
          <p class="mt-1 shop-muted">Fale com a loja e resolvemos juntos.</p>
          <UiButton
            :href="supportUrl"
            target="_blank"
            rel="noopener"
            variant="outline"
            icon="lucide:message-circle"
            class="mt-3"
          >
            Falar com a loja
          </UiButton>
        </div>

        <MoreBelow />
        </template>
      </div>
    </div>
  </main>
</template>
