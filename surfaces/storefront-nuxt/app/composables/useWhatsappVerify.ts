import { httpError } from '~/utils/httpError'
import { isInstalledApp } from '~/utils/installedApp'

interface StartResponse {
  code: string
  message?: string
  deep_link: string
  /** Celular: o envio direto pelo app (`whatsapp://`), que não tira esta aba do lugar.
   *  Vazio no computador (DEV-2026-120). */
  app_link?: string
  wa_number: string
  has_context?: boolean
  has_cart_context?: boolean
  /** A entrada acontece sempre NESTA aba, depois do toque no botão da resposta. Muda onde
   *  a resposta chega: neste aparelho (celular: tocar em "Voltar à loja" e voltar para
   *  cá) ou noutro (computador: tocar em "Liberar o Chrome" no celular). */
  return_mode?: WhatsappReturnMode
  /** O rótulo do botão da resposta, igual ao da mensagem. */
  return_button?: string
}

export type WhatsappReturnMode = 'same_device' | 'other_device'

interface StoredStart extends StartResponse {
  saved_at: number
}

// localStorage, e não sessionStorage: o app instalado no iPhone pode ser encerrado
// enquanto a pessoa está no WhatsApp, e o sessionStorage morre com ele (DEV-2026-112).
const START_STORAGE_KEY = 'shopman:wa-verify-start'
const START_TTL_MS = 10 * 60 * 1000

function readStoredStart (): StoredStart | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(START_STORAGE_KEY) || 'null') as StoredStart | null
    if (!value?.code || !value.deep_link || !value.wa_number || Date.now() - Number(value.saved_at) >= START_TTL_MS) return null
    return value
  } catch {
    return null
  }
}

function writeStoredStart (value: StoredStart | null) {
  try {
    if (value) window.localStorage.setItem(START_STORAGE_KEY, JSON.stringify(value))
    else window.localStorage.removeItem(START_STORAGE_KEY)
  } catch {
    // Sem storage, o link continua disponível enquanto a página viver.
  }
}

export type WhatsappStartStatus = 'idle' | 'loading' | 'ready' | 'unavailable' | 'error'

/**
 * Login por WhatsApp (fluxo access-link): o `start` leve guarda o contexto do site
 * (sacola + destino) sob um código NB-XxXx e devolve o deep link pré-preenchido. Sem
 * SSE/bind: a identidade é o número que envia a mensagem. O botão da resposta ("Voltar à
 * loja" no celular, "Liberar o Chrome" no computador) libera ESTA aba, que percebe a
 * entrada sozinha por `useWhatsappReturn` (DEV-2026-112).
 */
export function useWhatsappVerify () {
  const apiPath = useShopmanApiPath()
  const csrfHeaders = useShopmanCsrfHeaders()
  const { settleCart } = useCartState()

  const code = ref('')
  const message = ref('')
  const deepLink = ref('')
  const appLink = ref('')
  const waNumber = ref('')
  const hasCartContext = ref(false)
  const returnMode = ref<WhatsappReturnMode>('same_device')
  const returnButton = ref('')
  const status = ref<WhatsappStartStatus>('idle')

  // Se o Safari descartou a aba durante a ida ao WhatsApp, restaura exatamente a
  // mensagem que a pessoa enviou. O relógio/estado da espera é restaurado pelo
  // useWhatsappReturn; aqui preservamos o contexto visível e o plano B manual.
  if (import.meta.client) {
    const stored = readStoredStart()
    if (stored) {
      code.value = stored.code
      message.value = stored.message || (stored.code ? `#menu ${stored.code}` : '')
      deepLink.value = stored.deep_link
      appLink.value = stored.app_link || ''
      waNumber.value = stored.wa_number
      hasCartContext.value = Boolean(stored.has_cart_context || stored.has_context)
      returnMode.value = stored.return_mode || 'same_device'
      returnButton.value = stored.return_button || ''
      status.value = 'ready'
    }
  }

  function clear () {
    code.value = ''
    message.value = ''
    deepLink.value = ''
    appLink.value = ''
    waNumber.value = ''
    hasCartContext.value = false
    returnMode.value = 'same_device'
    returnButton.value = ''
    status.value = 'idle'
    if (import.meta.client) writeStoredStart(null)
  }

  async function start (next = '') {
    clear()
    status.value = 'loading'
    try {
      const cart = await settleCart().catch(() => null)
      const res = await $fetch<StartResponse>(apiPath('/api/v1/auth/whatsapp/start/'), {
        method: 'POST',
        headers: await csrfHeaders(),
        credentials: 'include',
        // O app instalado não se apresenta como Safari: a resposta o chama pelo nome.
        body: { next, installed: isInstalledApp() }
      })
      const cartNeedsContext = Boolean(cart && cart.items_count > 0 && !cart.is_empty)
      hasCartContext.value = Boolean(res.has_cart_context || res.has_context)
      if (cartNeedsContext && !hasCartContext.value) {
        code.value = ''
        message.value = ''
        deepLink.value = ''
        waNumber.value = ''
        status.value = 'error'
        return
      }
      code.value = res.code
      message.value = res.message || (res.code ? `#menu ${res.code}` : '')
      deepLink.value = res.deep_link
      appLink.value = res.app_link || ''
      waNumber.value = res.wa_number
      returnMode.value = res.return_mode || 'same_device'
      returnButton.value = res.return_button || ''
      status.value = 'ready'
      if (import.meta.client) {
        writeStoredStart({ ...res, message: message.value, saved_at: Date.now() })
      }
    } catch (error) {
      const { data } = httpError(error)
      status.value = data?.error_code === 'whatsapp_unavailable' ? 'unavailable' : 'error'
    }
  }

  return { code, message, deepLink, appLink, waNumber, hasCartContext, returnMode, returnButton, status, start, clear }
}
