import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { DOMWrapper } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import StockNotifyButton from '~/components/StockNotifyButton.vue'

// DEV-2026-1992: quem desligou as mensagens fica sabendo na hora que o aviso não chegaria.
const MESSAGES_OFF = 'Suas mensagens estão desligadas, e este aviso não chegaria. Ligue o WhatsApp em Preferências para receber.'

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  replace: vi.fn(),
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
  route: { path: '/menu', fullPath: '/menu', query: {} as Record<string, string>, hash: '' }
}))
mockNuxtImport('$fetch', () => mocks.fetch)
mockNuxtImport('useRoute', () => () => mocks.route)
mockNuxtImport('useRouter', () => () => ({ replace: mocks.replace, resolve: ({ path }: { path: string }) => ({ fullPath: path, href: path }), afterEach: vi.fn(), beforeResolve: vi.fn() }))
mockNuxtImport('useSonner', () => mocks.toast)

let wrapper: { unmount: () => void, get: (selector: string) => { trigger: (event: string) => Promise<void> } } | undefined

async function flush () {
  await new Promise(resolve => setTimeout(resolve, 0))
  await nextTick()
}

async function mountLoggedIn () {
  const { useShopSession } = await import('~/composables/useShopSession')
  useShopSession().setFromAuthSession({ is_authenticated: true, customer_name: 'Marina', customer_phone: '43999' })
  wrapper = await mountSuspended(StockNotifyButton, { props: { sku: 'CROISSANT', name: 'Croissant' } })
  await flush()
}

async function askForAlert () {
  await mountLoggedIn()
  await wrapper!.get('button').trigger('click')
  await nextTick()
  await new DOMWrapper(document.body.querySelector<HTMLElement>('[aria-label="Confirmar maioridade"]')!).trigger('click')
  await new DOMWrapper(document.body.querySelector<HTMLFormElement>('form')!).trigger('submit')
  await flush()
}

function sheet () {
  return document.body.textContent || ''
}

describe('Me avise com as mensagens desligadas', () => {
  beforeEach(() => {
    document.cookie = 'csrftoken=testtoken'
    mocks.replace.mockReset().mockResolvedValue(undefined)
    mocks.toast.error.mockClear()
    mocks.toast.success.mockClear()
    mocks.route.query = {}
    mocks.fetch.mockReset().mockRejectedValue(Object.assign(new Error('400'), { data: { detail: MESSAGES_OFF, field: 'whatsapp' } }))
    vi.stubGlobal('$fetch', mocks.fetch)
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  it('diz que o aviso não chegaria e leva a Preferências, sem dizer Anotado', async () => {
    await askForAlert()

    expect(sheet()).toContain(MESSAGES_OFF)
    expect(document.body.querySelector('a[href="/conta/preferencias"]')).not.toBeNull()
    expect(sheet()).not.toContain('Anotado')
    expect(mocks.toast.success).not.toHaveBeenCalled()
  })

  it('com a consulta fora do ar, mantém o formulário e pede para tentar de novo', async () => {
    const tryAgain = 'Não foi possível anotar este aviso agora. Tente de novo em instantes.'
    mocks.fetch.mockRejectedValue(Object.assign(new Error('503'), { data: { detail: tryAgain } }))
    await askForAlert()

    expect(mocks.toast.error).toHaveBeenCalledWith(tryAgain)
    expect(document.body.querySelector('form')).not.toBeNull()
    expect(document.body.querySelector('a[href="/conta/preferencias"]')).toBeNull()
    expect(mocks.toast.success).not.toHaveBeenCalled()
  })

  it('diz o mesmo a quem volta do login com o pedido guardado', async () => {
    mocks.route.query = { aviso: 'CROISSANT', aviso_intent: 'intent-1' }
    await mountLoggedIn()
    await flush()

    expect(sheet()).toContain(MESSAGES_OFF)
    expect(mocks.replace).toHaveBeenCalledWith({ path: '/menu', query: {}, hash: '' })
  })
})
