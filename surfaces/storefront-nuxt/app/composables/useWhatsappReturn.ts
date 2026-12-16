import type { AuthSessionResponse } from '~/types/shopman'
import { usePushStream } from './usePushStream'

export interface WhatsappClaimResponse extends Partial<AuthSessionResponse> {
  // `awaiting_release`: a mensagem chegou (login começado no computador) e falta o toque
  // em "Liberar o Chrome" na resposta. Não é `pending`: a tela não pode dizer que a
  // mensagem ainda não chegou (#3271).
  status: 'pending' | 'awaiting_release' | 'done'
  redirect?: string
  device_trusted?: boolean
}

export type WhatsappReturnState = 'idle' | 'waiting' | 'slow' | 'offline-or-error' | 'expired'

interface StoredWait {
  version: 1
  startedAt: number
  expiresAt: number
}

// A espera pertence à aba onde o cliente começou. O registro completo (início +
// expiração), e não apenas um booleano, sobrevive ao descarte da aba pelo Safari e
// permite restaurar inclusive o estado "demorando" ou "expirou" sem inventar prazo.
// Mora no localStorage: o app instalado no iPhone pode ser ENCERRADO enquanto a pessoa
// está no WhatsApp, e o sessionStorage morre com ele (DEV-2026-112). A liberação em si
// mora no servidor, sob a sessão deste navegador; aqui fica só a lembrança de perguntar.
const STORAGE_KEY = 'shopman:wa-return'
const WAIT_MS = 10 * 60 * 1000 // DOORMAN.LINK_STATE_TTL_SECONDS
const SLOW_AFTER_MS = 45 * 1000

function readWait (): StoredWait | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || 'null') as Partial<StoredWait> | null
    if (value?.version !== 1 || !Number.isFinite(value.startedAt) || !Number.isFinite(value.expiresAt)) return null
    return { version: 1, startedAt: Number(value.startedAt), expiresAt: Number(value.expiresAt) }
  } catch {
    // silêncio-deliberado: storage negado ou marca ilegível, sem espera a restaurar; a liberação mora no servidor
    return null
  }
}

function writeWait (value: StoredWait | null) {
  try {
    if (value) window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
    else window.localStorage.removeItem(STORAGE_KEY)
  } catch {
    // silêncio-deliberado: aba privada restrita: a espera continua válida enquanto a página viver.
  }
}

/** Há uma entrada pelo WhatsApp esperando por esta aba, ainda dentro do prazo. */
export function hasPendingWhatsappReturn (now = Date.now()): boolean {
  const wait = readWait()
  return Boolean(wait && wait.expiresAt > now)
}

function pollDelay (elapsed: number, failures: number): number {
  // Resposta rápida no começo; depois desacelera. Erros de rede também abrem o
  // intervalo, em vez de martelar um celular que já está sem conexão.
  const healthy = elapsed < 30_000 ? 4_000 : elapsed < 120_000 ? 7_000 : 15_000
  return Math.min(20_000, healthy + failures * 3_000)
}

export function useWhatsappReturn (onDone: (response: WhatsappClaimResponse) => void | Promise<void>) {
  const apiPath = useShopmanApiPath()
  const csrfHeaders = useShopmanCsrfHeaders()

  const state = ref<WhatsappReturnState>('idle')
  const checking = ref(false)
  // Resposta ao toque em "Já enviei. Conferir agora": quando a conferência volta sem a
  // mensagem, a tela DIZ que ainda não chegou. Antes o botão só girava e voltava igual,
  // e quem tocou não sabia se a loja tinha conferido (beta 05/11).
  const notArrived = ref(false)
  // A mensagem chegou e a liberação espera o toque no botão da resposta. Vale para
  // qualquer conferência, automática ou tocada: é um fato novo, não uma resposta ao
  // toque, e muda o que a pessoa tem de fazer (#3271).
  const awaitingRelease = ref(false)
  // O toque pode cair com uma conferência automática no meio: a resposta dela vale
  // como resposta ao toque, em vez de o toque se perder.
  let tapPending = false
  // Aviso por SSE que chegou com uma conferência no meio: ela não sabia do fato novo,
  // então a conferência roda de novo assim que terminar (#3810).
  let pushPending = false
  const waiting = computed(() => state.value === 'waiting' || state.value === 'slow' || state.value === 'offline-or-error')
  let active: StoredWait | null = null
  let timer: ReturnType<typeof setTimeout> | null = null
  let failures = 0

  // A casa avisa, no canal da sessão deste navegador, quando a liberação muda (a
  // mensagem chegou, o botão "Liberar" foi tocado): a tela pergunta na hora, sem
  // esperar o próximo poll, que segue como queda (ADR-016, #3810).
  const push = usePushStream('/sse/entrar', ['login-wait'], () => { void check() }, { auto: false })

  function clearTimer () {
    if (timer) clearTimeout(timer)
    timer = null
  }

  function setExpired () {
    clearTimer()
    push.close()
    state.value = 'expired'
    // Mantemos o registro expirado: se a aba for descartada/recarregada, a pessoa
    // vê a explicação e as saídas, em vez de voltar silenciosamente ao começo.
    if (active) writeWait(active)
  }

  function schedule () {
    clearTimer()
    if (!active || state.value === 'idle' || state.value === 'expired') return
    const remaining = active.expiresAt - Date.now()
    if (remaining <= 0) {
      setExpired()
      return
    }
    const elapsed = Date.now() - active.startedAt
    timer = setTimeout(() => { void check() }, Math.min(remaining, pollDelay(elapsed, failures)))
  }

  async function check (manual = false, tapped = false) {
    if (!active || state.value === 'idle' || state.value === 'expired') return
    if (tapped) {
      tapPending = true
      notArrived.value = false
    }
    if (checking.value) {
      if (!manual) pushPending = true
      return
    }
    if (Date.now() >= active.expiresAt) {
      setExpired()
      return
    }
    if (!manual && document.visibilityState !== 'visible') {
      schedule()
      return
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      failures += 1
      tapPending = false
      state.value = 'offline-or-error'
      schedule()
      return
    }

    checking.value = true
    try {
      const response = await $fetch<WhatsappClaimResponse>(apiPath('/api/v1/auth/whatsapp/claim/'), {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include'
      })
      failures = 0
      if (response?.status === 'done') {
        stop()
        await onDone(response)
        return
      }
      state.value = Date.now() - active.startedAt >= SLOW_AFTER_MS ? 'slow' : 'waiting'
      awaitingRelease.value = response?.status === 'awaiting_release'
      if (tapPending) notArrived.value = !awaitingRelease.value
    } catch {
      failures += 1
      state.value = 'offline-or-error'
    } finally {
      tapPending = false
      checking.value = false
      schedule()
    }
    if (pushPending && active) {
      pushPending = false
      void check()
    }
  }

  function onReturn () {
    // ``visibilitychange`` também dispara ao SAIR para o WhatsApp. Não force uma
    // consulta justamente quando a aba ficou escondida; foco/pageshow/online seguem
    // a mesma regra para não furar o backoff em background.
    if (document.visibilityState !== 'visible') {
      schedule()
      return
    }
    void check(true)
  }

  function listen () {
    document.addEventListener('visibilitychange', onReturn)
    window.addEventListener('focus', onReturn)
    window.addEventListener('pageshow', onReturn)
    window.addEventListener('online', onReturn)
    push.connect()
    schedule()
  }

  function unlisten () {
    document.removeEventListener('visibilitychange', onReturn)
    window.removeEventListener('focus', onReturn)
    window.removeEventListener('pageshow', onReturn)
    window.removeEventListener('online', onReturn)
    push.close()
  }

  function stop () {
    clearTimer()
    active = null
    failures = 0
    checking.value = false
    notArrived.value = false
    awaitingRelease.value = false
    tapPending = false
    pushPending = false
    state.value = 'idle'
    if (import.meta.client) {
      writeWait(null)
      unlisten()
    }
  }

  /** A pessoa abriu o WhatsApp: esta aba passa a esperar a mesma mensagem. */
  function arm () {
    if (!import.meta.client) return
    clearTimer()
    unlisten()
    active = { version: 1, startedAt: Date.now(), expiresAt: Date.now() + WAIT_MS }
    writeWait(active)
    failures = 0
    notArrived.value = false
    awaitingRelease.value = false
    state.value = 'waiting'
    listen()
  }

  onMounted(() => {
    const stored = readWait()
    if (!stored) return
    active = stored
    if (stored.expiresAt <= Date.now()) {
      state.value = 'expired'
      return
    }
    state.value = Date.now() - stored.startedAt >= SLOW_AFTER_MS ? 'slow' : 'waiting'
    listen()
    void check()
  })

  onBeforeUnmount(() => {
    clearTimer()
    unlisten()
  })

  return {
    state,
    waiting,
    checking,
    notArrived,
    awaitingRelease,
    arm,
    stop,
    checkNow: () => check(true, true)
  }
}
