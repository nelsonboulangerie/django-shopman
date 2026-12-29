<script setup lang="ts">
import type { Action, TrackingResponse } from '~/types/shopman'
import {
  EXPIRY_RECONCILE_INTERVAL_MS,
  hasLiveDeadline,
  paymentDeadlineLapsed,
  pollIntervalMs,
  ratingThanksView,
  shouldRetryExpiryReconcile,
  showsTrackingSkeleton,
  timelineActiveStep,
  timelineStepSrSuffix,
  trackingFreshness,
  trackingPanelClass,
  trackingPanelIcon,
  trackingPanelIconClass,
  trackingSideActionsPrimary,
  trackingStatusPanelActions
} from '~/presentation/orderTracking'
import { countdownPct, deadlineCountdown, isCountdownUrgent, remainingPhrase, serverClockOffsetMs } from '~/presentation/deadline'
import { orderAccessErrorView } from '~/presentation/orderAccess'
import { openOrderLink, splitOrderLinkParam } from '~/presentation/orderLink'
import { isHostedCheckout, showsPaymentBlock } from '~/presentation/payment'
import {
  canShareNatively,
  shareSummary,
  whatsAppShareHref
} from '~/utils/share'
import { takeCardHandoff } from '~/utils/cardHandoff'
import { takeJustPlaced } from '~/utils/justPlaced'

// A página é a mesma com ou sem o selo do link do aviso (`/pedido/<ref>~<selo>`):
// trocar para a URL limpa não remonta a tela.
definePageMeta({
  key: route => `pedido-${String(route.params.ref || '').split('~')[0]}`
})

const route = useRoute()
const router = useRouter()
const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
// O parâmetro pode trazer o selo do link do aviso (DEV-2026-093); o pedido é o ref.
const orderRef = computed(() => splitOrderLinkParam(String(route.params.ref || '')).ref)
// Chegou pelo link do aviso: a leitura espera a troca do selo, que só acontece no
// navegador (o cookie da sessão nasce lá). Sem isso, o servidor leria o pedido sem
// acesso e a tela piscaria "Não encontramos este pedido" antes de abrir.
const arrivedWithCapability = Boolean(splitOrderLinkParam(String(route.params.ref || '')).capability)
const capabilityExchanging = ref(arrivedWithCapability)
// Ref esmaecido no prefixo (canal/data) + cauda em destaque (o que o cliente usa).
const refParts = computed(() => orderRefParts(orderRef.value))
// "Conversar com a loja" já abre com o contexto do pedido — o cliente não precisa
// explicar do zero qual pedido é. Prefere a URL de suporte pronta do backend
// (copy configurável no Admin); só recompõe localmente se ela não vier.
const supportUrl = computed(() => tracking.value?.support_url
  || withWhatsAppText(tracking.value?.whatsapp_url || '', `Preciso de ajuda com o pedido ${orderRef.value}`))
// Avaliação começa SEM seleção — exige um toque do cliente antes de enviar, para
// a nota não sair enviesada em 5★ por padrão.
const rating = ref(0)
const comment = ref('')
const actionPending = ref<Record<string, boolean>>({})
const ratingOpen = ref(false)
// Depois de enviar a avaliação, o próprio sheet vira o estado de "obrigado" — um
// agradecimento claro, não um toast que some. O rate_order some no refresh, então
// o sheet segue vivo por `ratingOpen`/`ratingSubmitted`, não pela ação.
const ratingSubmitted = ref(false)
const { performAction: performReorderAction, conflict, pending: reorderPending } = useReorder()
// Forward the session cookie on SSR so order access resolves on first paint
// (same pattern as the account pages) — otherwise the server fetch lands
// unauthenticated and the page renders the "not found" fallback for a customer
// who can actually see this order.
const requestHeaders = import.meta.server ? useRequestHeaders(['cookie']) : undefined

const { data, pending, error, refresh, execute } = await useFetch<TrackingResponse>(
  () => apiPath(`/api/v1/tracking/${encodeURIComponent(orderRef.value)}/`),
  {
    credentials: 'include',
    headers: requestHeaders,
    lazy: true,
    server: !arrivedWithCapability,
    immediate: !arrivedWithCapability
  }
)
// Só a primeira carga avisa a espera: refresh em segundo plano (SSE, poll) não
// é espera do cliente. A troca do selo do link do aviso também é espera.
const firstLoadPending = computed(() => capabilityExchanging.value || showsTrackingSkeleton(pending.value, Boolean(data.value)))
usePageContentPending(firstLoadPending)

const tracking = computed(() => data.value || null)
const errorView = computed(() => orderAccessErrorView((error.value as { statusCode?: number } | null)?.statusCode, 'tracking'))
const loginHref = computed(() => `/entrar?next=${encodeURIComponent(`/pedido/${orderRef.value}`)}`)
// Com o prazo de pagar vencido, cancelar à mão não tem mais o que fazer: o
// pedido está sendo cancelado pelo prazo.
// Aberto só pelo link do aviso: cancelar, avaliar e pedir de novo pedem a entrada.
// O servidor já as tirou da lista e manda o convite que ocupa o lugar delas.
const loginInvite = computed(() => tracking.value?.login_invite || null)
// A conta dona do pedido que ainda não confirmou o código (`step_up`): o código é pedido
// aqui, e o acompanhamento volta inteiro quando ele confere.
const orderStepUpOpen = ref(false)
const openedByOrderLink = computed(() => tracking.value?.access_mode === 'capability')
const cancelAction = computed(() => paymentLapsed.value
  ? null
  : tracking.value?.actions.find(action => action.ref === 'cancel_order' && action.enabled) || null)
// Depois que o preparo começou não há cancelar (dono, 06/11/2026): no lugar, o
// convite para falar com o responsável, pela mesma ouvidoria da avaliação.
const cancellationContactAction = computed(() => tracking.value?.actions.find(action => action.ref === 'request_cancellation_contact' && action.enabled) || null)
const cancellationContact = computed(() => tracking.value?.cancellation_contact || null)
// O diálogo de cancelar diz o que acontece com o dinheiro (o valor que volta, a
// reserva do cartão desfeita, ou nada cobrado) na mesma frase do aviso à loja.
const cancelDialogDescription = computed(() => [
  tracking.value?.copy.cancel_dialog_message,
  tracking.value?.cancel_dialog_money_line
].filter(Boolean).join(' '))
const rateAction = computed(() => tracking.value?.actions.find(action => action.ref === 'rate_order' && action.enabled) || null)
// Estado de agradecimento (título/mensagem + se cabe confete) montado a partir da
// copy e da nota escolhida. A copy é omotenashi (configurável), nunca inventada aqui.
const ratingThanks = computed(() => ratingThanksView(tracking.value?.copy, rating.value))
// Depois de avaliar: a ouvidoria (nota até 3, o servidor decide) e o convite do
// Google, que vale para TODA nota (a política do Google proíbe convidar só quem
// gostou). Quem não gostou vê a ouvidoria primeiro; o convite continua abaixo.
const ratingFollowup = computed(() => tracking.value?.rating_followup || null)
const contactAction = computed(() => tracking.value?.actions.find(action => action.ref === 'request_contact' && action.enabled) || null)
// Mesmo convite para toda nota (política do Google); só o tom muda: quem gostou
// ouve "coisa boa é pra compartilhar", quem não gostou não ouve festa.
const googleInviteTitle = computed(() => {
  const copy = tracking.value?.copy
  const lowRating = !!contactAction.value || !!ratingFollowup.value?.contact_requested
  return (lowRating ? copy?.rating_google_title : copy?.rating_google_share_title) || ''
})
const reorderAction = computed(() => tracking.value?.actions.find(action => action.ref === 'reorder' && action.enabled) || null)
// O bloco de pagamento inline (PAYMENT-TRACKING-MERGE) desenha o botão do cartão
// e o copia-e-cola do Pix; não os repetimos no painel de status.
const BLOCK_OWNED_ACTIONS = new Set(['copy_pix', 'pay_card'])
const promiseActions = computed(() => tracking.value?.promise.actions.filter(action => action.enabled && !BLOCK_OWNED_ACTIONS.has(action.ref)) || [])
const promiseTone = computed(() => tracking.value?.promise.tone || 'info')
const statusPanelActions = computed(() => trackingStatusPanelActions(promiseActions.value, reorderAction.value, promiseTone.value))
const statusPanelClass = computed(() => trackingPanelClass(promiseTone.value))
const statusPanelIconClass = computed(() => trackingPanelIconClass(promiseTone.value))
const statusPanelIcon = computed(() => trackingPanelIcon(promiseTone.value))
// Bloco de pagamento inline (PAYMENT-TRACKING-MERGE): aparece quando o degrau é
// de pagamento — o promise carrega o método e o payload (Pix com/sem código, ou
// cartão com link). O countdown do Pix é o próprio `promise.deadline_at`.
const showPaymentBlock = computed(() => {
  const t = tracking.value
  if (!t?.promise) return false
  if (paymentLapsed.value) return false
  return showsPaymentBlock({
    payment_method: t.promise.payment_method,
    pix_qr_code: t.promise.pix_qr_code,
    pix_copy_paste: t.promise.pix_copy_paste,
    checkout_url: t.promise.checkout_url,
    mock_payment_enabled: t.mock_payment_enabled,
  })
})
// "Fale conosco" em destaque quando há risco (danger) e quando o pedido saiu para
// entrega — o trecho mais sensível, com courier terceirizado e sem rastreio.
const showSupportInStatusPanel = computed(() => Boolean(
  tracking.value?.whatsapp_url &&
  (promiseTone.value === 'danger' || tracking.value?.promise.state === 'dispatched')
))
const hasStatusPanelActions = computed(() => Boolean(
  statusPanelActions.value.length ||
  showSupportInStatusPanel.value
))
const showReorderAction = computed(() => Boolean(
  reorderAction.value && !statusPanelActions.value.some(action => action.ref === 'reorder')
))
const showSupportAction = computed(() => Boolean(
  tracking.value?.whatsapp_url && !showSupportInStatusPanel.value
))
// Um (e só um) botão primary no card de Ações (regra em `trackingSideActionsPrimary`).
const sideActionsPrimary = computed(() => trackingSideActionsPrimary({
  cancellationContact: Boolean(cancellationContactAction.value && !cancellationContact.value?.requested),
  rate: Boolean(rateAction.value),
  reorder: showReorderAction.value,
  support: showSupportAction.value
}))
const showSideActions = computed(() => Boolean(
  tracking.value &&
  (cancelAction.value || loginInvite.value || cancellationContact.value || showReorderAction.value || showSupportAction.value ||
    shareHref.value || tracking.value?.pickup_info?.directions_url)
))
const showDeliveryTab = computed(() => Boolean(tracking.value?.pickup_info || tracking.value?.fulfillments.length))
const deliveryTabLabel = computed(() => tracking.value?.is_delivery
  ? (tracking.value.copy.delivery_heading || 'Entrega')
  : (tracking.value?.pickup_info?.heading || 'Retirada'))
const trackingTabsListClass = 'no-scrollbar relative flex h-auto w-full justify-start gap-6 overflow-x-auto border-b bg-transparent p-0'
const trackingTabsTriggerClass = 'rounded-none border-b-2 border-transparent bg-transparent px-1 py-2 text-muted-foreground shadow-none data-[state=active]:border-primary data-[state=active]:bg-transparent data-[state=active]:text-foreground data-[state=active]:shadow-none'
const progressTimelineStep = computed(() => timelineActiveStep(tracking.value?.progress_steps || []))

// Deadline vivo (timeouts transparentes): countdown ancorado em server_now_iso
// quando a promise pede contagem (ex.: prazo de confirmação/pagamento).
// Conteúdo dependente do relógio (contador, frescor) só renderiza DEPOIS do
// mount: no SSR o relógio é o do servidor e no cliente é o do aparelho, e a
// diferença dava hydration mismatch. Com o gate, SSR e primeira hidratação
// batem (ambos sem o tempo vivo); o valor entra logo após montar.
const mounted = ref(false)
const clientNow = ref(Date.now())
const serverOffset = computed(() => serverClockOffsetMs(tracking.value?.server_now_iso, Date.now()))
const nowMs = computed(() => clientNow.value + serverOffset.value)
const deadlineLive = computed(() => tracking.value && hasLiveDeadline(tracking.value.promise))
const deadlineCount = computed(() => deadlineLive.value ? deadlineCountdown(tracking.value!.promise.deadline_at, nowMs.value) : null)
// Barra de tempo restante: a janela é ancorada no que sobra no primeiro render
// (a projeção não expõe o início real) e a barra drena honestamente de cheia a
// vazia. Re-ancora se o deadline mudar (ex.: novo prazo num novo estado).
const deadlineWindowSeconds = ref(0)
// Um refresh de reconciliação por expiração de prazo. Reseta a CADA novo deadline
// (ex.: janela de PIX → janela de confirmação) para o segundo prazo sequencial
// também disparar o refresh — sem isso, ele só disparava uma vez por vida da página.
let deadlineHandled = false
watch(() => tracking.value?.promise.deadline_at, () => {
  deadlineWindowSeconds.value = 0
  deadlineHandled = false
})
watch(deadlineCount, count => {
  if (count && count.totalSeconds > 0 && deadlineWindowSeconds.value === 0) {
    deadlineWindowSeconds.value = count.totalSeconds
  }
}, { immediate: true })
const deadlinePct = computed(() => deadlineCount.value ? countdownPct(deadlineCount.value.totalSeconds, deadlineWindowSeconds.value) : 0)
// Prazo de PAGAR zerado com o pedido ainda ativo no último fetch: o QR e o
// "Cancelar pedido" saem da tela até o servidor trazer o cancelamento.
const paymentLapsed = computed(() => mounted.value && paymentDeadlineLapsed(
  tracking.value?.promise,
  deadlineCount.value?.isExpired,
  tracking.value?.is_active
))
const deadlineUrgent = computed(() => isCountdownUrgent(deadlinePct.value))
// Cartão em um toque (P2-09): quem acabou de enviar o pedido com cartão já decidiu
// pagar. Assim que o link do pagamento seguro chega, a tela leva até ele, uma vez só
// (a marca é do checkout, fica na aba e vence em minutos). O botão "Pagar com cartão"
// continua no bloco, para quem voltou sem pagar.
// Fica DEPOIS de `paymentLapsed`: a observação roda na hora (`immediate`), e ler o
// bloco de pagamento antes de o prazo existir derruba a página inteira no servidor.
const cardHandoffUrl = computed(() => {
  const promise = tracking.value?.promise
  if (!showPaymentBlock.value || !promise || !isHostedCheckout(promise.payment_method)) return ''
  return promise.checkout_url || ''
})
watch(cardHandoffUrl, (url) => {
  if (!url || !import.meta.client || !tracking.value) return
  if (takeCardHandoff(tracking.value.ref)) window.location.assign(url)
}, { immediate: true })

// Frescor do dado: idade viva "Atualizado há X", que vira aviso se um poll falhar
// (idade > 2× a janela de frescor do servidor). Só em pedidos ativos — um pedido
// finalizado não precisa de contagem, o carimbo estático basta.
const freshness = computed(() => trackingFreshness(
  tracking.value?.last_updated_iso,
  nowMs.value,
  (tracking.value?.stale_after_seconds ?? 30) * 2
))

// Reconexão / volta de foco → reconcilia NA HORA (não espera o próximo poll):
// grande alívio do "esperei e nada" quando o operador muda o status.
const { isOnline, watchConnectivity } = useConnectivity()
watchConnectivity(() => {
  if (!tracking.value?.is_active) return
  if (tracking.value.payment_due) void checkPayment()
  else void refresh()
})
// Banner de offline imediato no acompanhamento (paridade com a tela de pagamento):
// o cliente vê "sem conexão" na hora, sem depender do limiar de frescor (~60s).
const showOfflineBanner = computed(() => Boolean(tracking.value?.is_active && !isOnline.value))

// Push instantâneo por SSE (G1): o backend emite no canal order-<ref> a cada
// mudança de status/pagamento; aqui refazemos o fetch canônico na hora, sem
// esperar o poll. Convidado sem login cai no poll (o Django recusa o canal dele).
useOrderTrackingStream(orderRef, () => { if (tracking.value?.is_active) void refresh() })

// Conferir o pagamento é COMANDO, não efeito da leitura: o GET só lê. Enquanto o
// pedido deve pagamento, a tela pede a conferência ao abrir, ao voltar para a aba
// e quando o pedido passa a dever (o aceite chegou por SSE). É assim que a volta
// do Stripe vê o pagamento na hora, mesmo com o webhook atrasado, e que o Pix que
// não ganhou código no aceite ganha agora. O worker é a rede de quem fechou a aba.
const paymentCheckPending = ref(false)
async function checkPayment () {
  if (!import.meta.client || paymentCheckPending.value || !tracking.value?.payment_due) return
  paymentCheckPending.value = true
  try {
    const headers = await csrfHeaders()
    data.value = await $fetch<TrackingResponse>(
      apiPath(`/api/v1/orders/${encodeURIComponent(orderRef.value)}/payment/check/`),
      { method: 'POST', headers, credentials: 'include' }
    )
  } catch {
    // silêncio-deliberado: a conferência é um atalho; o acompanhamento segue no poll e no SSE.
  } finally {
    paymentCheckPending.value = false
  }
}
watch(() => tracking.value?.payment_due, (due, wasDue) => {
  if (due && !wasDue && mounted.value) void checkPayment()
})

// Linhas do resumo (ícone + valor) — mesma diagramação do overlay de revisão do
// checkout (componente OrderSummaryRows), a partir da projeção do pedido.
const summaryRows = computed(() => {
  const t = tracking.value
  if (!t) return []
  const rows: { icon: string, lines: string[], muted?: string }[] = [
    { icon: t.is_delivery ? 'lucide:bike' : 'lucide:store', lines: [t.is_delivery ? (t.copy.delivery_heading || 'Entrega') : (t.pickup_info?.heading || 'Retirada')] }
  ]
  if (t.delivery_address) rows.push({ icon: 'lucide:map-pin', lines: [t.delivery_address] })
  // O combinado que a pessoa escolheu no checkout ("hoje · 19:30 às 20:00") e o
  // horário previsto vinham prontos do servidor e não apareciam em lugar
  // nenhum: o resumo listava tipo de entrega, taxa e pagamento, mas nunca
  // QUANDO. `schedule_display` vem sempre que houve janela (a encomenda também
  // conta); `eta_display`, quando há previsão.
  const schedule = t.schedule_display || t.when_display
  if (schedule) rows.push({ icon: 'lucide:calendar-clock', lines: [schedule] })
  if (t.eta_display) rows.push({ icon: 'lucide:timer', lines: [`Previsto para ${t.eta_display}`] })
  const paymentLabel = t.payment_status_label
  if (paymentLabel) rows.push({ icon: 'lucide:credit-card', lines: [paymentLabel] })
  if (t.tax_id_display) rows.push({ icon: 'lucide:file-text', lines: [`CPF na nota ${t.tax_id_display}`] })
  if (t.gift) {
    rows.push({ icon: 'lucide:gift', lines: [t.gift.recipient_name ? `Presente para ${t.gift.recipient_name}` : 'Presente'] })
  }
  return rows
})

let tick: ReturnType<typeof setInterval> | null = null
let poll: ReturnType<typeof setInterval> | null = null
onMounted(async () => {
  mounted.value = true
  clientNow.value = Date.now()
  tick = setInterval(() => { clientNow.value = Date.now() }, 1000)
  if (arrivedWithCapability) {
    await openOrderLink(String(route.params.ref || ''), {
      exchange: async (ref, cap) => $fetch(apiPath(`/api/v1/tracking/${encodeURIComponent(ref)}/access/`), {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include',
        body: { cap }
      }),
      replace: path => router.replace(path)
    })
    capabilityExchanging.value = false
    await execute()
  }
  void checkPayment()
  poll = setInterval(() => {
    if (tracking.value?.is_active) void refresh()
  }, pollIntervalMs(tracking.value?.stale_after_seconds))
})
onBeforeUnmount(() => {
  if (tick) clearInterval(tick)
  if (poll) clearInterval(poll)
})

// Ao zerar o prazo, o backend decide (deadline_action). Quem cancela é o worker,
// segundos depois, então a UI insiste: refresh a cada 3 s enquanto o pedido
// segue ativo com o MESMO prazo, até 10 vezes. O poll segue como rede.
let expiryTimer: ReturnType<typeof setTimeout> | null = null
async function reconcileExpiry (deadlineAt: string | null | undefined, attempts: number) {
  await refresh()
  const stillLapsed = Boolean(tracking.value?.is_active && tracking.value?.promise.deadline_at === deadlineAt)
  if (shouldRetryExpiryReconcile(attempts + 1, stillLapsed)) {
    expiryTimer = setTimeout(() => { void reconcileExpiry(deadlineAt, attempts + 1) }, EXPIRY_RECONCILE_INTERVAL_MS)
  }
}
watch(() => deadlineCount.value?.isExpired, expired => {
  if (expired && !deadlineHandled && tracking.value?.is_active) {
    deadlineHandled = true
    void reconcileExpiry(tracking.value?.promise.deadline_at, 0)
  }
})
onBeforeUnmount(() => {
  if (expiryTimer) clearTimeout(expiryTimer)
})

// Mensagem de sucesso específica e mais quente por ação (um "Atualizado." seco não
// honra um cancelamento ou um "recebi meu pedido"). Cai no genérico se a ação não
// tiver copy própria.
function actionSuccessMessage (action: Action): string {
  if (action.ref === 'cancel_order') return tracking.value?.copy.cancel_success_title || 'Pedido cancelado.'
  if (action.ref === 'confirm_received') return 'Que bom que chegou. Bom apetite!'
  return 'Tudo certo, atualizamos seu pedido.'
}

async function requestCancellationContact () {
  const action = cancellationContactAction.value
  if (!action) return
  // Sem toast: o próprio bloco vira "Combinado", e o toast repetiria a frase.
  await postAction(action, { origin: 'cancellation' }, { silent: true })
}

// O sim do "Cancelar pedido": a caixa só fecha quando a resposta chega, com sucesso ou
// recusa (a recusa já relê o pedido e troca o botão pelo convite de falar com a loja).
const cancelOpen = ref(false)
async function confirmCancel () {
  const action = cancelAction.value
  if (!action) return
  await postAction(action)
  cancelOpen.value = false
}

async function refreshAfterConfirmedAction () {
  const confirmed = data.value
  try {
    await refresh()
    if (!error.value) return
  } catch { /* silêncio-deliberado: a ação confirmada vale, e o aviso abaixo diz que a atualização está pendente */ }
  data.value = confirmed
  error.value = undefined
  if (import.meta.client) useSonner.info('Ação confirmada. A atualização do acompanhamento está pendente.')
}

async function postAction (action: Action, body: Record<string, unknown> = {}, { silent = false } = {}) {
  actionPending.value = { ...actionPending.value, [action.ref]: true }
  try {
    const headers = await csrfHeaders()
    if (action.idempotency === 'required' || action.idempotency === 'recommended') {
      headers['x-idempotency-key'] = newRemoteMutationKey(action.ref)
    }
    data.value = await $fetch<TrackingResponse>(apiPath(action.href), {
      method: remoteMethod(action.method),
      headers,
      credentials: 'include',
      body
    })
    if (import.meta.client && !silent) useSonner.success(actionSuccessMessage(action))
    await refreshAfterConfirmedAction()
    return true
  } catch (e) {
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível concluir. Tente de novo ou fale conosco.'))
    // O cancelar recusado (o preparo começou no mesmo instante) relê o pedido: a
    // tela troca o botão pelo convite de falar com o responsável.
    if (action.ref === 'cancel_order') await refresh().catch(() => {}) // silêncio-deliberado: o erro já saiu no toast acima; o acompanhamento segue no SSE
    return false
  } finally {
    actionPending.value = omitKey(actionPending.value, action.ref)
  }
}

// Envia a avaliação. Em vez de fechar e piscar um toast, o próprio sheet vira o
// estado de "obrigado"; uma nota positiva ganha confete no mesmo instante (o
// confete já respeita movimento reduzido). Fluxo próprio — não passa pelo toast
// genérico de postAction.
async function submitRating () {
  const action = rateAction.value
  // Exige uma nota escolhida (>0) antes de enviar — sem seleção, não submete.
  if (!action || rating.value < 1) return
  actionPending.value = { ...actionPending.value, [action.ref]: true }
  try {
    const headers = await csrfHeaders()
    if (action.idempotency === 'required' || action.idempotency === 'recommended') {
      headers['x-idempotency-key'] = newRemoteMutationKey(action.ref)
    }
    data.value = await $fetch<TrackingResponse>(apiPath(action.href), {
      method: remoteMethod(action.method),
      headers,
      credentials: 'include',
      body: { rating: rating.value, comment: comment.value }
    })
    ratingSubmitted.value = true
    if (import.meta.client && ratingThanks.value.celebrate) dispararConfetti()
    await refreshAfterConfirmedAction()
  } catch (e) {
    if (import.meta.client) useSonner.error(errorDetail(e, tracking.value?.copy.rating_failed_message || 'Não foi possível concluir. Tente de novo ou fale conosco.'))
  } finally {
    actionPending.value = omitKey(actionPending.value, action.ref)
  }
}

async function requestContact () {
  const action = contactAction.value
  if (!action) return
  // Sem toast: o próprio bloco vira "Combinado", e o toast repetiria a frase.
  await postAction(action, {}, { silent: true })
}

// O formulário do Google não aceita texto pronto: no mesmo toque que abre o
// Google, o comentário vai para a área de transferência, e lá é só colar. O
// cliente revê e publica (ou não) pela própria mão. Se a cópia falha, a tela diz
// e mostra o comentário para copiar à mão: colar nada no Google seria a surpresa (K2).
const googleCopyFailed = ref(false)
function copyCommentForGoogle () {
  const text = ratingFollowup.value?.comment?.trim()
  if (!text || !import.meta.client) return
  if (!navigator.clipboard?.writeText) {
    googleCopyFailed.value = true
    return
  }
  navigator.clipboard.writeText(text).then(
    () => { googleCopyFailed.value = false },
    () => { googleCopyFailed.value = true }
  )
}

function closeRatingSheet () {
  ratingOpen.value = false
}
// Zera o estado ao ABRIR (não ao fechar): reabrir começa sempre no formulário
// limpo, e o "obrigado" não pisca de volta pro form durante a animação de saída.
watch(ratingOpen, open => {
  if (open) {
    ratingSubmitted.value = false
    rating.value = 0
    comment.value = ''
  }
})

function actionRoute (action: Action) {
  return action.href || '/'
}

function actionIcon (action: Action) {
  if (action.ref === 'reorder') return 'lucide:rotate-ccw'
  if (action.ref === 'pay_now' || action.ref.includes('payment')) return 'lucide:credit-card'
  if (action.ref === 'confirm_received') return 'lucide:package-check'
  if (action.ref === 'track_courier') return 'lucide:map-pin'
  return 'lucide:arrow-right'
}

function canRunInlineAction (action: Action) {
  return action.kind === 'mutation'
}

async function handleStatusPanelAction (action: Action) {
  if (action.ref === 'reorder') {
    await performReorderSafely(action)
    return
  }
  if (action.kind === 'mutation') {
    await postAction(action)
  }
}

async function performReorderSafely (action: Action | null | undefined) {
  if (!action) return
  await performReorderAction(action).catch(() => null) // silêncio-deliberado: o useReorder já avisa a falha (toast ou folha de conflito)
}

// "Simular pagamento" (DEBUG/staging): captura por gateway mock, para testar o
// fluxo Pix/cartão de ponta a ponta sem gateway real. O bloco inline emite; aqui
// disparamos a mutação e reconciliamos o acompanhamento.
const mockPending = ref(false)
async function mockConfirmPayment () {
  if (mockPending.value) return
  mockPending.value = true
  try {
    const headers = await csrfHeaders()
    headers['x-idempotency-key'] = newRemoteMutationKey(`mock-confirm:${orderRef.value}`)
    await $fetch(apiPath(`/api/v1/payment/${encodeURIComponent(orderRef.value)}/mock-confirm/`), {
      method: 'POST', headers, credentials: 'include'
    })
    await refresh()
  } catch (e) {
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível simular o pagamento.'))
  } finally {
    mockPending.value = false
  }
}

// Fila de espera: a fornada saiu e a vaga é do cliente por um prazo. O
// acompanhamento é a superfície que SEMPRE existe — a notificação pode não ter
// chegado (janela do WhatsApp, número trocado), e mesmo assim o prazo corre.
const waitlistPending = ref(false)
const waitlistState = computed(() => tracking.value?.waitlist_state || 'none')
const waitlistDeadlineLeft = computed(() => {
  const deadline = tracking.value?.waitlist_deadline
  if (!deadline || waitlistState.value !== 'confirming') return ''
  const ms = new Date(deadline).getTime() - nowMs.value
  if (!Number.isFinite(ms) || ms <= 0) return ''
  // Por extenso ("Faltam 14 min 45 s"): a frase principal, logo acima, diz o
  // horário do prazo ("até 13h27"), e "14:45" ao lado dele se leria como hora.
  return remainingPhrase(Math.floor(ms / 1000))
})

async function confirmWaitlistSlot () {
  if (waitlistPending.value) return
  waitlistPending.value = true
  try {
    const headers = await csrfHeaders()
    headers['x-idempotency-key'] = newRemoteMutationKey(`waitlist-confirm:${orderRef.value}`)
    await $fetch(apiPath(`/api/v1/orders/${encodeURIComponent(orderRef.value)}/waitlist-confirm/`), {
      method: 'POST', headers, credentials: 'include'
    })
    await refresh()
  } catch (e) {
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível confirmar agora.'))
    await refresh()
  } finally {
    waitlistPending.value = false
  }
}

// Substituir apaga a sacola que o cliente montou, e isso não se desfaz: a consequência
// é nomeada e o aceite é explícito, como na porta da oferta. As duas chaves já existiam
// no registro (`REORDER_CONFLICT_REPLACE_HELP`/`_ACK_LABEL`) e não chegavam à tela.
const replaceAcknowledged = ref(false)
watch(conflict, () => { replaceAcknowledged.value = false })

function dismissReorderConflict () {
  conflict.value = null
}

// Momento yoin: o checkout marcou NESTE navegador que o pedido acabou de ser
// fechado (`utils/justPlaced`), e a tela consome a marca UMA vez, quando o
// backend diz que o pedido já pode ser comemorado (`placement_secured`). A
// celebração é o confete: efêmera, sem ocupar layout. O banner fixo saiu: repetia
// notícia velha (no fluxo Pix ele aterrissava DEPOIS do pagamento, dizendo
// "Pedido recebido") e competia com o painel.
const yoinCelebrado = ref(false)
watchEffect(() => {
  if (!import.meta.client || yoinCelebrado.value || !tracking.value?.placement_secured) return
  if (!takeJustPlaced(tracking.value.ref)) return
  yoinCelebrado.value = true
  nextTick(() => dispararConfetti())
})
// Enviar resumo: folha nativa do sistema quando existe (WhatsApp, Mensagens,
// a escolha é do cliente), com o link do WhatsApp como fallback no desktop.
// Vai o TEXTO do pedido (itens, quando, onde), montado no servidor, e nenhum
// link: o link do pedido só abre para quem o fez, e quem o recebia caía em
// "Não encontramos este pedido" (beta 06/11).
const shareText = computed(() => tracking.value?.share_text?.trim() || '')
const shareHref = computed(() => whatsAppShareHref(shareText.value))
async function compartilhar (event: MouseEvent) {
  if (!canShareNatively() || !shareText.value) return
  event.preventDefault()
  // A folha do sistema que recusa não pode acabar em nada: o aviso traz o WhatsApp.
  await shareSummary(shareText.value, shareHref.value, notice => useSonner(notice.message, { action: notice.action }))
}

// O cartão do link repete o que a mensagem já disse: o número do pedido. É o link
// que a casa mais manda, e chegar como "Pedido NB-260903-A19" em vez do nome da
// loja é o que faz o cliente reconhecer antes de tocar.
useSeoMeta({
  title: () => tracking.value ? `Pedido ${tracking.value.ref}` : 'Acompanhamento',
  description: () => tracking.value?.copy.page_meta_description || 'Acompanhe seu pedido',
  ogTitle: () => tracking.value ? `Pedido ${tracking.value.ref}` : 'Acompanhamento',
  ogDescription: () => tracking.value?.copy.page_meta_description || 'Acompanhe seu pedido',
  twitterTitle: () => tracking.value ? `Pedido ${tracking.value.ref}` : 'Acompanhamento',
  twitterDescription: () => tracking.value?.copy.page_meta_description || 'Acompanhe seu pedido'
})
</script>

<template>
  <main class="shop-section pt-0">
    <div class="shop-breadcrumb-bar mb-4">
      <div class="shop-container py-2">
        <UiBreadcrumbs
          :items="[
            { label: 'Início', link: '/' },
            { label: 'Pedidos', link: '/conta/pedidos' },
            { label: `Pedido ${orderRef}` }
          ]"
        />
      </div>
    </div>
    <div class="shop-container grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
      <section class="shop-stack-block">
        <div>
          <p class="shop-kicker">{{ tracking?.copy.page_kicker || 'Acompanhamento' }}</p>
          <h1 class="mt-1 shop-title">
            {{ tracking?.copy.order_ref_label || 'Pedido' }}<br>
            <span class="text-xl font-normal text-muted-foreground">{{ refParts.prefix }}</span>{{ refParts.tail }}
          </h1>
        </div>

        <!-- Yoin: fechamento do pedido. Some assim que o cliente volta. -->
        <!-- Skeleton que espelha o layout real (painel de status + abas), não um
             bloco único que não conta o que está por vir. -->
        <div v-if="firstLoadPending" class="shop-stack-block">
          <UiSkeleton class="h-40 rounded-lg" />
          <div class="flex gap-6">
            <UiSkeleton class="h-6 w-20 rounded" />
            <UiSkeleton class="h-6 w-20 rounded" />
          </div>
          <UiSkeleton class="h-48 rounded-lg" />
        </div>

        <UiAlert v-else-if="error" variant="warning" :icon="errorView.icon">
          <UiAlertTitle>{{ errorView.title }}</UiAlertTitle>
          <UiAlertDescription>
            <div class="shop-stack-block">
              <p>{{ errorView.message }}</p>
              <div class="flex flex-col gap-2 sm:flex-row">
                <UiButton v-if="errorView.showLogin" :to="loginHref" icon="lucide:log-in">Entrar</UiButton>
                <UiButton v-if="errorView.canRetry" variant="outline" icon="lucide:rotate-cw" @click="refresh">Tentar de novo</UiButton>
                <UiButton to="/menu" variant="ghost" icon="lucide:utensils">Ver cardápio</UiButton>
              </div>
            </div>
          </UiAlertDescription>
        </UiAlert>

        <template v-else-if="tracking">
          <UiAlert v-if="tracking.convenience_pending?.length" role="status" variant="warning" icon="lucide:info">
            Pedido confirmado. Estamos tentando salvar suas escolhas para a próxima vez. Você não precisa repetir o pedido.
          </UiAlert>
          <UiAlert
            variant="default"
            :class="statusPanelClass"
            :icon="statusPanelIcon"
            :icon-class="statusPanelIconClass"
          >
            <!-- Sinal de vida no próprio ícone, sem texto extra ao lado do
                 título. `animate-pulse` sozinho é opacidade 1→0.5 em 2s: num
                 ícone de 16px ninguém vê. O que se percebe é o halo que expande
                 e some (`animate-ping`) atrás dele. Só enquanto o dado está
                 fresco — envelhecendo, quem fala é o carimbo com o botão de
                 recuperar. `motion-safe` respeita movimento reduzido. -->
            <template #icon>
              <span class="relative mt-0.5 flex size-4 shrink-0 items-center justify-center">
                <span
                  v-if="mounted && tracking.is_active && !freshness.isStale"
                  class="absolute inline-flex size-full rounded-full bg-current opacity-40 motion-safe:animate-ping"
                  aria-hidden="true"
                />
                <Icon :name="statusPanelIcon" :class="['relative size-4 shrink-0', statusPanelIconClass]" />
              </span>
            </template>
            <!-- O título quebra linha em vez de terminar em reticências: "Maximiliano
                 vem buscar seu pedido" continua inteiro no celular (L2, decisão 7 = B). -->
            <UiAlertTitle class="line-clamp-none leading-snug text-foreground">
              {{ tracking.promise.title || tracking.status_label }}
            </UiAlertTitle>
            <UiAlertDescription class="w-full text-muted-foreground">
              <div class="w-full shop-stack-block">
                <p>{{ tracking.promise.message || tracking.copy.promise_fallback_message }}</p>

                <!-- Cancelamento: o motivo e o destino do dinheiro, numa frase com o
                     valor. Vem ANTES do convite para pedir de novo (a nota de
                     rodapé): primeiro o cliente sabe do dinheiro. -->
                <div
                  v-if="tracking.status === 'cancelled' && (tracking.cancellation_note || tracking.cancellation_money_line)"
                  class="mt-2 space-y-1 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm"
                  data-cancellation-info
                >
                  <p v-if="tracking.cancellation_note">
                    <span class="font-semibold">{{ tracking.copy.cancelled_reason_title }}:</span>
                    {{ tracking.cancellation_note }}
                  </p>
                  <p v-if="tracking.cancellation_money_line" data-cancellation-money>
                    {{ tracking.cancellation_money_line }}
                  </p>
                </div>

                <!-- Nota de rodapé: complemento opcional, sem rótulo. Fica em tom
                     secundário para não competir com o aviso principal. -->
                <p v-if="tracking.promise.footnote" class="shop-body">{{ tracking.promise.footnote }}</p>

                <!-- Fila de espera: a promessa em duas fases, dita na tela que
                     sempre existe. Esperar não cobra nada; o chamado tem relógio;
                     a saída é dita sem culpa e com a porta aberta. -->
                <div
                  v-if="waitlistState === 'fermata'"
                  class="mt-2 space-y-1 rounded-md border bg-muted/40 p-3 text-sm"
                  data-waitlist="fermata"
                >
                  <p class="font-semibold">{{ tracking.copy.waitlist_waiting_title }}</p>
                  <p>{{ tracking.copy.waitlist_waiting_message }}</p>
                  <p v-if="tracking.waitlist_planned_for_display" class="shop-body">
                    Fornada prevista para {{ tracking.waitlist_planned_for_display }}.
                  </p>
                </div>

                <div
                  v-else-if="waitlistState === 'confirming'"
                  class="mt-2 space-y-2 rounded-md border border-primary/40 bg-primary/5 p-3 text-sm"
                  data-waitlist="confirming"
                >
                  <!-- O chamado (a fornada ficou pronta, o que fazer e até quando) é a
                       frase principal do painel, logo acima; aqui ficam só o relógio e
                       o botão. Antes o cartão repetia o chamado com outras palavras. -->
                  <p v-if="waitlistDeadlineLeft" class="tabular-nums font-semibold" aria-live="polite">
                    {{ waitlistDeadlineLeft }}
                  </p>
                  <!-- Aberto só pelo link do aviso, confirmar a vaga pede a entrada. -->
                  <UiButton
                    v-if="openedByOrderLink && loginInvite"
                    :to="loginInvite.href"
                    icon="lucide:log-in"
                  >
                    {{ loginInvite.cta_label }}
                  </UiButton>
                  <UiButton
                    v-else
                    :disabled="waitlistPending"
                    :loading="waitlistPending"
                    @click="confirmWaitlistSlot"
                  >
                    {{ tracking.copy.waitlist_confirm_cta }}
                  </UiButton>
                </div>

                <p
                  v-else-if="waitlistState === 'confirmed'"
                  class="mt-2 rounded-md border bg-muted/40 p-3 text-sm font-semibold"
                  data-waitlist="confirmed"
                >
                  {{ tracking.copy.waitlist_confirmed_title }}
                </p>

                <div
                  v-else-if="waitlistState === 'released'"
                  class="mt-2 space-y-1 rounded-md border bg-muted/40 p-3 text-sm"
                  data-waitlist="released"
                >
                  <p class="font-semibold">{{ tracking.copy.waitlist_released_title }}</p>
                  <p>{{ tracking.copy.waitlist_released_message }}</p>
                </div>

                <!-- Offline imediato: o cliente vê "sem conexão" na hora, sem esperar
                     o dado ficar velho pelo limiar de frescor. -->
                <p v-if="showOfflineBanner" class="flex items-center gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-sm text-amber-800 dark:text-amber-300" role="status" data-decisive="state">
                  <Icon name="lucide:wifi-off" class="size-3.5 shrink-0" />
                  Sem conexão no momento. Reconectamos e atualizamos assim que a internet voltar.
                </p>

                <!-- role="timer" marca a região para AT; sem aria-live, para o valor
                     que tica a cada 1s não inundar o leitor de tela. -->
                <div v-if="mounted && deadlineCount && !deadlineCount.isExpired" class="space-y-2" role="timer">
                  <div class="flex items-center gap-2 text-sm font-semibold">
                    <Icon name="lucide:timer" :size="18" :class="deadlineUrgent ? 'text-destructive' : statusPanelIconClass" />
                    <span class="text-muted-foreground">{{ tracking.promise_deadline_label || 'Tempo restante' }}</span>
                    <span class="ml-auto tabular-nums" :class="deadlineUrgent ? 'text-destructive' : 'text-foreground'" data-decisive="state">{{ deadlineCount.mmss }}</span>
                  </div>
                  <UiProgress :model-value="deadlinePct" :class="deadlineUrgent ? '[&>div]:bg-destructive' : ''" />
                </div>

                <!-- Ponte de expiração: no instante em que o prazo zera, o timer some
                     e um refresh reconcilia. Enquanto a projeção nova não chega, um
                     estado explícito evita a tela piscar sem explicação. -->
                <p v-else-if="mounted && deadlineCount?.isExpired && tracking.is_active" class="flex items-center gap-2 shop-meta" role="status" aria-live="polite" data-expiry-bridge>
                  <Icon name="lucide:rotate-cw" class="size-3.5 shrink-0 animate-spin" />
                  <template v-if="paymentLapsed && tracking.promise.payment_method === 'pix'">
                    O Pix venceu. Não pague este código. Estamos atualizando seu pedido…
                  </template>
                  <template v-else>
                    O prazo terminou. Estamos atualizando seu pedido…
                  </template>
                </p>

                <div v-if="hasStatusPanelActions" class="w-full pt-1">
                  <span class="sr-only">Ações disponíveis</span>
                  <div class="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                    <template v-for="action in statusPanelActions" :key="action.ref">
                      <UiButton
                        v-if="action.ref === 'reorder'"
                        class="min-h-11"
                        :icon="actionIcon(action)"
                        :loading="!!reorderPending[orderRef]"
                        @click="handleStatusPanelAction(action)"
                      >
                        {{ action.label }}
                      </UiButton>
                      <UiButton
                        v-else-if="action.kind === 'link' && action.href"
                        class="min-h-11"
                        :to="actionRoute(action)"
                        :icon="actionIcon(action)"
                      >
                        {{ action.label }}
                      </UiButton>
                      <!-- Link de fora da loja (o rastreio do entregador da TaOn):
                           abre em outra aba para o acompanhamento seguir aberto. -->
                      <UiButton
                        v-else-if="action.kind === 'external' && action.href"
                        class="min-h-11"
                        :href="action.href"
                        target="_blank"
                        rel="noopener noreferrer"
                        :variant="action.priority === 'primary' ? 'default' : 'outline'"
                        :icon="actionIcon(action)"
                      >
                        {{ action.label }}
                      </UiButton>
                      <UiButton
                        v-else-if="canRunInlineAction(action)"
                        class="min-h-11"
                        :icon="actionIcon(action)"
                        :loading="!!actionPending[action.ref]"
                        @click="handleStatusPanelAction(action)"
                      >
                        {{ action.label }}
                      </UiButton>
                      <!-- Ação decorativa (kind="instruction", ex.: "Retirar pedido"):
                           rótulo não-clicável, não um botão morto sem destino. -->
                      <span
                        v-else-if="action.kind === 'instruction'"
                        class="inline-flex items-center gap-2 rounded-md border bg-card px-3 py-2 shop-body text-muted-foreground"
                      >
                        <Icon :name="actionIcon(action)" class="size-4 shrink-0" />
                        {{ action.label }}
                      </span>
                    </template>
                    <UiButton v-if="showSupportInStatusPanel" class="min-h-11" :href="supportUrl" target="_blank" rel="noopener noreferrer" variant="secondary" icon="lucide:circle-help">
                      {{ tracking.copy.support_label }}
                    </UiButton>
                  </div>
                </div>
                <!-- Frescor só quando envelhece. Enquanto o dado está fresco, o
                     ícone do painel já pulsa dizendo "ao vivo" — repetir
                     "Atualizado agora mesmo" a cada ciclo era mobília, e dentro
                     do alerta parecia um terceiro recado da promessa. Quando um
                     poll falha, aí sim vira informação, com o botão de recuperar. -->
                <div
                  v-if="mounted && tracking.is_active && freshness.isStale"
                  class="flex flex-wrap items-center gap-x-2 gap-y-1 border-t pt-2 shop-meta"
                  :class="freshness.isStale ? 'text-destructive' : ''"
                >
                  <span class="flex items-center gap-2" aria-live="polite">
                    <Icon
                      v-if="freshness.isStale"
                      name="lucide:rotate-cw"
                      class="size-3.5 shrink-0 animate-spin"
                    />
                    {{ freshness.text }}
                  </span>
                  <!-- Recuperação de tela velha: botão de tamanho real (alvo de toque
                       ≥44px), não um link minúsculo. Só quando há copy de CTA. -->
                  <UiButton
                    v-if="freshness.isStale && tracking.copy.stale_cta"
                    variant="outline"
                    icon="lucide:rotate-cw"
                    @click="() => refresh()"
                  >{{ tracking.copy.stale_cta }}</UiButton>
                </div>

              </div>
            </UiAlertDescription>
          </UiAlert>

          <!-- Bloco de pagamento INLINE (PAYMENT-TRACKING-MERGE): o Pix/cartão
               vivem aqui, no próprio acompanhamento, não numa segunda tela. -->
          <PaymentBlock
            v-if="showPaymentBlock"
            :promise="tracking.promise"
            :copy="tracking.copy"
            :total-display="tracking.total_display"
            :mock-enabled="tracking.mock_payment_enabled"
            :mock-pending="mockPending"
            @mock-confirm="mockConfirmPayment"
          />

          <UiCard class="py-3">
            <UiCardContent class="px-4 py-0">
              <UiTabs default-value="history" class="space-y-2">
                <UiTabsList :pill="false" :class="trackingTabsListClass">
                  <UiTabsTrigger :pill="false" value="history" :class="trackingTabsTriggerClass">Histórico</UiTabsTrigger>
                  <UiTabsTrigger :pill="false" value="summary" :class="trackingTabsTriggerClass">Resumo</UiTabsTrigger>
                  <UiTabsTrigger v-if="showDeliveryTab" :pill="false" value="delivery" :class="trackingTabsTriggerClass">{{ deliveryTabLabel }}</UiTabsTrigger>
                </UiTabsList>

                <UiTabsContent value="history">
                  <UiTimeline v-if="tracking.progress_steps.length" :model-value="progressTimelineStep">
                    <UiTimelineItem
                      v-for="(step, index) in tracking.progress_steps"
                      :key="step.key"
                      :step="index + 1"
                      class="group-data-[orientation=vertical]/timeline:ms-10"
                    >
                      <UiTimelineHeader>
                        <UiTimelineSeparator
                          class="group-data-[orientation=vertical]/timeline:-left-7 group-data-[orientation=vertical]/timeline:h-[calc(100%-1.5rem-0.25rem)] group-data-[orientation=vertical]/timeline:translate-y-6.5"
                        />
                        <UiTimelineDate v-if="step.timestamp_display">{{ step.timestamp_display }}</UiTimelineDate>
                        <UiTimelineTitle :class="step.state === 'cancelled' ? 'text-destructive' : ''">
                          {{ step.label }}<span v-if="timelineStepSrSuffix(step)" class="sr-only">{{ timelineStepSrSuffix(step) }}</span>
                        </UiTimelineTitle>
                        <!-- Passo cancelado: indicador próprio (X destrutivo), nunca um
                             check verde de "concluído" — a timeline não pode contradizer
                             o painel de status em tom danger. -->
                        <UiTimelineIndicator
                          v-if="step.state === 'cancelled'"
                          class="flex size-6 items-center justify-center border-none bg-destructive text-destructive-foreground group-data-[orientation=vertical]/timeline:-left-7"
                        >
                          <Icon name="lucide:x" :size="16" />
                        </UiTimelineIndicator>
                        <!-- Passo ATUAL: o contrato separa `current` de `completed`, e
                             carimbar o check no passo em andamento dizia "já foi" sobre
                             o que está acontecendo agora. Ponto cheio, não ✓. -->
                        <UiTimelineIndicator
                          v-else-if="step.state === 'current'"
                          class="flex size-6 items-center justify-center border-none bg-primary text-primary-foreground group-data-[orientation=vertical]/timeline:-left-7"
                        >
                          <span class="size-2 rounded-full bg-primary-foreground" />
                        </UiTimelineIndicator>
                        <UiTimelineIndicator
                          v-else
                          class="group-data-completed/timeline-item:bg-primary group-data-completed/timeline-item:text-primary-foreground flex size-6 items-center justify-center group-data-completed/timeline-item:border-none group-data-[orientation=vertical]/timeline:-left-7"
                        >
                          <Icon
                            name="lucide:check"
                            :size="16"
                            class="group-not-data-completed/timeline-item:hidden"
                          />
                        </UiTimelineIndicator>
                      </UiTimelineHeader>
                    </UiTimelineItem>
                  </UiTimeline>
                  <p v-else class="px-1 py-6 text-center shop-muted">Ainda não há histórico para este pedido.</p>
                </UiTabsContent>

                <UiTabsContent value="summary">
                  <!-- O Resumo conta o que a revisão do checkout contou: itens com
                       preço, a conta inteira e o que o cliente informou. Fonte =
                       projeção do pedido. -->
                  <div class="px-1" data-tracking-summary>
                    <ul v-if="tracking.items.length" class="space-y-1">
                      <li v-for="item in tracking.items" :key="item.sku" class="flex items-baseline justify-between gap-3 shop-body">
                        <span class="min-w-0">
                          <span class="font-semibold tabular-nums">{{ item.qty }}×</span>
                          {{ item.name }}
                        </span>
                        <span class="flex shrink-0 items-baseline gap-2 tabular-nums" data-tracking-item-price>
                          <span v-if="item.full_total_display" class="shop-meta text-muted-foreground" data-tracking-item-full-price data-decisive="price"><span class="sr-only">antes </span><s>{{ item.full_total_display }}</s></span>
                          <span data-decisive="price">{{ item.total_display }}</span>
                        </span>
                      </li>
                    </ul>
                    <p v-else class="shop-muted">Os itens deste pedido aparecem aqui.</p>

                    <dl class="mt-3 space-y-1 border-t pt-3 text-sm" data-tracking-summary-bill>
                      <div v-if="tracking.subtotal_display" class="flex items-baseline justify-between gap-3">
                        <dt class="shop-muted">Subtotal</dt>
                        <dd class="tabular-nums" data-decisive="price">{{ tracking.subtotal_display }}</dd>
                      </div>
                      <div v-for="discount in tracking.discount_lines || []" :key="discount.label" class="flex items-baseline justify-between gap-3">
                        <dt class="shop-muted">{{ discount.label }}</dt>
                        <dd class="tabular-nums text-promotion" data-decisive="price">- {{ discount.amount_display }}</dd>
                      </div>
                      <div v-if="tracking.delivery_fee_display" class="flex items-baseline justify-between gap-3">
                        <dt class="shop-muted">Entrega<span v-if="tracking.delivery_distance_display"> · {{ tracking.delivery_distance_display }}</span></dt>
                        <dd class="tabular-nums" data-decisive="price">{{ tracking.delivery_fee_display }}</dd>
                      </div>
                      <div class="flex items-baseline justify-between gap-3">
                        <dt class="shop-body font-semibold">{{ tracking.copy.total_label }}</dt>
                        <dd class="font-semibold tabular-nums" data-decisive="total">{{ tracking.total_display }}</dd>
                      </div>
                    </dl>

                    <UiSeparator class="my-3" />

                    <OrderSummaryRows :rows="summaryRows" />

                    <!-- Bilhete do presente e observação: a mesma superfície da revisão. -->
                    <p v-if="tracking.gift?.message" class="mt-3 rounded-lg bg-muted/50 p-3" data-tracking-summary-gift>
                      <span class="mb-0.5 block shop-kicker">Cartão do presente</span>
                      <span class="shop-body italic">“{{ tracking.gift.message }}”</span>
                    </p>
                    <p v-if="tracking.customer_notes" class="mt-3 rounded-lg bg-muted/50 p-3" data-tracking-summary-notes>
                      <span class="mb-0.5 block shop-kicker">Observação</span>
                      <span class="shop-body">{{ tracking.customer_notes }}</span>
                    </p>
                  </div>
                </UiTabsContent>

                <UiTabsContent v-if="showDeliveryTab" value="delivery">
                  <div class="shop-stack-block">
                    <!-- A retirada responde "quando" antes de "onde": o horário
                         escolhido no finalizar é o compromisso do pedido. -->
                    <UiAlert v-if="tracking.pickup_info?.when_display" data-tracking-pickup-when>
                      <UiAlertTitle>Horário</UiAlertTitle>
                      <UiAlertDescription>{{ tracking.pickup_info.when_display }}</UiAlertDescription>
                    </UiAlert>
                    <UiAlert v-if="tracking.pickup_info">
                      <UiAlertTitle>Endereço</UiAlertTitle>
                      <UiAlertDescription>
                        {{ tracking.pickup_info.address }}
                        <UiButton v-if="tracking.pickup_info.directions_url" :href="tracking.pickup_info.directions_url" target="_blank" rel="noopener noreferrer" class="mt-2 w-full border-transparent bg-brass text-brass-foreground hover:bg-brass/90 sm:w-auto">
                          {{ tracking.pickup_info.directions_label }}
                        </UiButton>
                      </UiAlertDescription>
                    </UiAlert>
                    <UiItem v-for="fulfillment in tracking.fulfillments" :key="`${fulfillment.status}-${fulfillment.tracking_code}`" class="rounded-lg border p-3">
                      <UiItemContent>
                        <UiItemTitle data-decisive="state">{{ fulfillment.status_label }}</UiItemTitle>
                        <UiItemDescription v-if="fulfillment.tracking_label">{{ fulfillment.tracking_label }}</UiItemDescription>
                      </UiItemContent>
                      <UiItemActions>
                        <UiButton v-if="fulfillment.tracking_url" :href="fulfillment.tracking_url" target="_blank" rel="noopener noreferrer" variant="outline">Rastrear</UiButton>
                      </UiItemActions>
                    </UiItem>
                  </div>
                </UiTabsContent>
              </UiTabs>
            </UiCardContent>
          </UiCard>

          <!-- A nota fiscal chega digital: aqui, quando autorizada. -->
          <OrderFiscalNote v-if="tracking.fiscal_note" :note="tracking.fiscal_note" />

          <!-- Encomenda não retirada: o recibo do que ficou com a loja (#3538). -->
          <OrderRetentionReceipt v-if="tracking.retention_receipt" :receipt="tracking.retention_receipt" />
        </template>
      </section>

      <aside v-if="tracking && (showSideActions || rateAction || ratingOpen)" class="space-y-4 lg:sticky lg:top-24 lg:self-start">
        <UiCard class="gap-3 py-4">
          <UiCardHeader class="pb-0">
            <UiCardTitle>Ações</UiCardTitle>
          </UiCardHeader>
          <UiCardContent class="space-y-2">
            <div
              v-if="cancellationContact"
              class="space-y-2 rounded-lg border border-border p-4"
              data-cancellation-contact
            >
              <!-- Pedido de contato já feito: "Quer cancelar?" é pergunta e mente ali.
                   O título vira a confirmação do que aconteceu. -->
              <p class="font-semibold">
                {{ cancellationContact.requested ? tracking.copy.cancellation_contact_done_title : tracking.copy.cancellation_contact_title }}
              </p>
              <p v-if="cancellationContact.requested" class="text-sm text-muted-foreground" role="status">
                {{ tracking.copy.rating_contact_done }}
              </p>
              <template v-else-if="cancellationContactAction">
                <p class="text-sm text-muted-foreground">{{ tracking.copy.cancellation_contact_message }}</p>
                <UiButton
                  class="h-auto min-h-9 w-full whitespace-normal py-2 text-center"
                  :variant="sideActionsPrimary === 'cancellation_contact' ? 'default' : 'secondary'"
                  icon="lucide:message-circle"
                  :loading="!!actionPending[cancellationContactAction.ref]"
                  @click="requestCancellationContact"
                >
                  {{ cancellationContactAction.label }}
                </UiButton>
              </template>
            </div>
            <!-- Avaliar em destaque (primary); as demais ficam secundárias. -->
            <UiButton v-if="rateAction" class="w-full" icon="lucide:star" @click="ratingOpen = true">
              Avaliar pedido
            </UiButton>
            <UiButton
              v-if="showReorderAction"
              :variant="sideActionsPrimary === 'reorder' ? 'default' : 'secondary'"
              :loading="!!reorderPending[orderRef]"
              icon="lucide:rotate-ccw"
              class="w-full"
              @click="performReorderSafely(reorderAction!)"
            >
              {{ reorderAction!.label }}
            </UiButton>
            <UiButton v-if="showSupportAction" :href="supportUrl" target="_blank" rel="noopener noreferrer" :variant="sideActionsPrimary === 'support' ? 'default' : 'secondary'" icon="lucide:circle-help" class="w-full">
              {{ tracking.copy.support_label }}
            </UiButton>
            <!-- "Como chegar" também aqui: na retirada é a ação mais útil, e
                 ficava escondida só dentro da aba. Externa (mapa), então href +
                 target, nunca pelo roteador interno. -->
            <UiButton
              v-if="tracking.pickup_info?.directions_url"
              :href="tracking.pickup_info.directions_url"
              target="_blank"
              rel="noopener noreferrer"
              variant="secondary"
              icon="lucide:map-pin"
              class="w-full"
            >
              {{ tracking.pickup_info.directions_label }}
            </UiButton>
            <!-- Enviar resumo é permanente: serve mais com o pedido pronto do que
                 logo depois do checkout, onde vivia preso ao banner do yoin. -->
            <UiButton v-if="mounted && shareHref" :href="shareHref" target="_blank" rel="noopener" variant="secondary" icon="lucide:share-2" class="w-full" @click="compartilhar">
              {{ tracking.share_cta }}
            </UiButton>
            <!-- Aberto só pelo link do aviso: no lugar de cancelar (e de avaliar e
                 pedir de novo), o convite para entrar, que volta a este pedido. -->
            <div
              v-if="loginInvite"
              class="space-y-2 rounded-lg border border-border p-4"
              data-login-invite
            >
              <p class="text-sm text-muted-foreground">{{ loginInvite.message }}</p>
              <UiButton v-if="loginInvite.step_up" variant="secondary" icon="lucide:shield-check" class="w-full" data-order-step-up @click="orderStepUpOpen = true">
                {{ loginInvite.cta_label }}
              </UiButton>
              <UiButton v-else :to="loginInvite.href" variant="secondary" icon="lucide:log-in" class="w-full">
                {{ loginInvite.cta_label }}
              </UiButton>
            </div>
            <UiAlertDialog v-if="cancelAction" v-model:open="cancelOpen">
              <UiAlertDialogTrigger as-child>
                <UiButton variant="destructive" class="w-full">{{ tracking.copy.cancel_cta }}</UiButton>
              </UiAlertDialogTrigger>
              <UiAlertDialogContent>
                <UiAlertDialogHeader>
                  <UiAlertDialogTitle>{{ tracking.copy.cancel_dialog_title }}</UiAlertDialogTitle>
                  <UiAlertDialogDescription>{{ cancelDialogDescription }}</UiAlertDialogDescription>
                </UiAlertDialogHeader>
                <UiAlertDialogFooter>
                  <UiAlertDialogCancel :disabled="!!actionPending[cancelAction.ref]">{{ tracking.copy.cancel_dialog_back }}</UiAlertDialogCancel>
                  <!-- O sim gira na caixa até o cancelamento responder (#3627); ver `confirmCancel`. -->
                  <UiButton :loading="!!actionPending[cancelAction.ref]" @click="confirmCancel">{{ tracking.copy.cancel_dialog_confirm }}</UiButton>
                </UiAlertDialogFooter>
              </UiAlertDialogContent>
            </UiAlertDialog>
          </UiCardContent>
        </UiCard>

        <BottomSheet
          v-if="rateAction || ratingOpen"
          v-model:open="ratingOpen"
          max-width="md"
          :title="ratingSubmitted ? ratingThanks.title : 'Avaliar pedido'"
          :description="ratingSubmitted ? ratingThanks.message : (tracking.copy.rating_thanks || 'Sua nota ajuda a loja a melhorar.')"
        >
          <!-- Estado de obrigado: o envio dá lugar a um agradecimento claro, com um
               selo de sucesso e a nota que o cliente deixou (só leitura). Quando a
               nota é positiva, o confete já disparou no envio. -->
          <div
            v-if="ratingSubmitted"
            class="flex flex-col items-center gap-4 px-4 py-8 text-center"
            role="status"
            aria-live="polite"
          >
            <span class="flex size-16 items-center justify-center rounded-full bg-success/10 text-success">
              <Icon name="lucide:circle-check" class="size-9" />
            </span>
            <UiStarRating :model-value="rating" :max="5" size="lg" readonly class="justify-center" />
            <div v-if="ratingFollowup" class="flex w-full flex-col gap-3 text-left">
              <div
                v-if="contactAction || ratingFollowup.contact_requested"
                class="space-y-2 rounded-lg border border-border p-4"
                data-rating-contact
              >
                <p class="font-semibold">{{ tracking.copy.rating_contact_title }}</p>
                <p v-if="ratingFollowup.contact_requested" class="text-sm text-muted-foreground" role="status">
                  {{ tracking.copy.rating_contact_done }}
                </p>
                <template v-else-if="contactAction">
                  <p class="text-sm text-muted-foreground">{{ tracking.copy.rating_contact_message }}</p>
                  <UiButton
                    class="w-full"
                    icon="lucide:message-circle"
                    :loading="!!actionPending[contactAction.ref]"
                    @click="requestContact"
                  >
                    {{ contactAction.label }}
                  </UiButton>
                </template>
              </div>
              <div
                v-if="ratingFollowup.google_review_url"
                class="space-y-2 rounded-lg border border-border p-4"
                data-rating-google
              >
                <p class="font-semibold">{{ googleInviteTitle }}</p>
                <p class="text-sm text-muted-foreground">{{ tracking.copy.rating_google_message }}</p>
                <UiButton
                  :href="ratingFollowup.google_review_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="w-full"
                  variant="secondary"
                  icon="lucide:star"
                  @click="copyCommentForGoogle"
                >
                  {{ tracking.copy.rating_google_cta }}
                </UiButton>
                <template v-if="ratingFollowup.comment">
                  <p v-if="googleCopyFailed" class="text-xs text-muted-foreground" data-rating-google-copy-failed>
                    Não deu para copiar. Copie seu comentário daqui:
                  </p>
                  <p v-if="googleCopyFailed" class="select-all rounded-md border border-border p-2 text-sm">
                    {{ ratingFollowup.comment }}
                  </p>
                  <p v-else class="text-xs text-muted-foreground">
                    {{ tracking.copy.rating_google_copied }}
                  </p>
                </template>
              </div>
            </div>
          </div>
          <div v-else class="shop-stack-block px-4 py-4">
            <UiStarRating v-model="rating" :max="5" size="lg" class="justify-center" />
            <UiTextarea
              v-model="comment"
              :rows="3"
              :placeholder="tracking.copy.rating_comment_placeholder"
              :aria-label="tracking.copy.rating_comment_aria_label || tracking.copy.rating_comment_placeholder"
            />
          </div>
          <template #footer>
            <UiButton v-if="ratingSubmitted" class="w-full" size="lg" variant="secondary" @click="closeRatingSheet">Fechar</UiButton>
            <UiButton v-else class="w-full" size="lg" :disabled="rating < 1" :loading="!!actionPending['rate_order']" @click="submitRating">{{ tracking.copy.rating_submit_label }}</UiButton>
          </template>
        </BottomSheet>
      </aside>

      <AccountStepUpDialog
        v-model:open="orderStepUpOpen"
        purpose="order"
        description="Para ver o endereço completo e cancelar o pedido, confirme com o código que enviamos."
        @confirmed="refresh()"
      />

      <UiAlertDialog :open="!!conflict" @update:open="open => { if (!open) dismissReorderConflict() }">
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>{{ conflict?.copy.title.title || 'Sacola já tem itens' }}</UiAlertDialogTitle>
            <UiAlertDialogDescription>{{ conflict?.copy.message.message || conflict?.detail }}</UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <!-- Uma ação por conflict.actions (Adicionar + Substituir), com a label
               vinda do backend. "Adicionar" (append) some antes: forçava o cliente
               a substituir ou cancelar. Substituir descarta a sacola atual, então
               fica em outline (menos proeminente que somar). -->
          <UiField v-if="conflict?.actions.some(action => action.ref.includes('replace'))" orientation="horizontal">
            <UiFieldContent>
              <UiFieldLabel for="reorder-replace-ack">
                {{ conflict?.copy.replace_ack_label?.message || 'Entendo que os itens atuais serão removidos.' }}
              </UiFieldLabel>
              <UiFieldDescription>{{ conflict?.copy.replace_help?.message }}</UiFieldDescription>
            </UiFieldContent>
            <UiCheckbox id="reorder-replace-ack" v-model="replaceAcknowledged" />
          </UiField>
          <UiAlertDialogFooter class="flex-col gap-2 sm:flex-row">
            <UiAlertDialogCancel>{{ conflict?.copy.cancel_label?.title || 'Manter minha sacola' }}</UiAlertDialogCancel>
            <template v-if="conflict">
              <UiAlertDialogAction
                v-for="action in conflict.actions"
                :key="action.ref"
                :variant="action.ref.includes('replace') ? 'outline' : 'default'"
                :disabled="action.ref.includes('replace') && !replaceAcknowledged"
                @click="performReorderSafely(action)"
              >
                {{ action.label }}
              </UiAlertDialogAction>
            </template>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>
    </div>
  </main>
</template>
