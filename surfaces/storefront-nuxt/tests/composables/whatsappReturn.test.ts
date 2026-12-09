import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { useWhatsappReturn } from '~/composables/useWhatsappReturn'

const STORAGE_KEY = 'shopman:wa-return'
let claim = vi.fn(async () => ({ status: 'pending' }))

registerEndpoint('/api/v1/auth/whatsapp/claim/', {
  method: 'POST',
  handler: () => claim()
})

class FakeEventSource {
  static instances: FakeEventSource[] = []
  url: string
  listeners: Record<string, Array<() => void>> = {}
  onerror: (() => void) | null = null
  onopen: (() => void) | null = null
  readyState = 0
  closed = false

  constructor (url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  addEventListener (name: string, handler: () => void) {
    ;(this.listeners[name] ||= []).push(handler)
  }

  emit (name: string) {
    ;(this.listeners[name] || []).forEach(h => h())
  }

  close () { this.closed = true; this.readyState = 2 }
}

async function mountReturn (onDone = vi.fn()) {
  let result!: ReturnType<typeof useWhatsappReturn>
  const Host = defineComponent({
    setup () {
      result = useWhatsappReturn(onDone)
      return () => h('div')
    }
  })
  const wrapper = await mountSuspended(Host)
  return { result, wrapper, onDone }
}

describe('useWhatsappReturn — recuperação da volta', () => {
  beforeEach(() => {
    localStorage.clear()
    claim = vi.fn(async () => ({ status: 'pending' }))
    Object.defineProperty(navigator, 'onLine', { value: true, configurable: true })
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    FakeEventSource.instances = []
    vi.stubGlobal('EventSource', FakeEventSource as unknown as typeof EventSource)
  })

  it('persiste prazo e restaura a espera da mesma aba', async () => {
    const first = await mountReturn()
    first.result.arm()

    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
    expect(saved.version).toBe(1)
    expect(saved.expiresAt).toBeGreaterThan(saved.startedAt)
    await first.wrapper.unmount()

    const restored = await mountReturn()
    await flushPromises()
    expect(restored.result.waiting.value).toBe(true)
    expect(claim).toHaveBeenCalledOnce()
    await restored.wrapper.unmount()
  })

  it('expõe falha de rede e deixa a conferência manual recuperável', async () => {
    claim = vi.fn(async () => { throw new Error('offline') })
    const mounted = await mountReturn()
    mounted.result.arm()

    await mounted.result.checkNow()

    expect(mounted.result.state.value).toBe('offline-or-error')
    expect(mounted.result.waiting.value).toBe(true)
    expect(localStorage.getItem(STORAGE_KEY)).not.toBeNull()
    await mounted.wrapper.unmount()
  })

  it('o toque em conferir que volta sem a mensagem vira "ainda não chegou"', async () => {
    const mounted = await mountReturn()
    mounted.result.arm()
    expect(mounted.result.notArrived.value).toBe(false)

    await mounted.result.checkNow()

    expect(claim).toHaveBeenCalledOnce()
    expect(mounted.result.notArrived.value).toBe(true)
    expect(mounted.result.state.value).toBe('waiting')

    // Nova tentativa começa limpa; abrir o WhatsApp de novo também.
    mounted.result.arm()
    expect(mounted.result.notArrived.value).toBe(false)
    await mounted.wrapper.unmount()
  })

  it('a mensagem chegou e falta liberar: não vira "ainda não chegou" (#3271)', async () => {
    claim = vi.fn(async () => ({ status: 'awaiting_release' }))
    const mounted = await mountReturn()
    mounted.result.arm()

    await mounted.result.checkNow()

    expect(mounted.result.awaitingRelease.value).toBe(true)
    expect(mounted.result.notArrived.value).toBe(false)
    // Continua esperando: só o toque em "Liberar" na resposta deixa a aba entrar.
    expect(mounted.result.waiting.value).toBe(true)
    expect(mounted.onDone).not.toHaveBeenCalled()

    // Abrir o WhatsApp de novo começa uma tentativa nova, sem o estado da anterior.
    mounted.result.arm()
    expect(mounted.result.awaitingRelease.value).toBe(false)
    await mounted.wrapper.unmount()
  })

  it('a conferência automática também traz a notícia de que a mensagem chegou', async () => {
    claim = vi.fn(async () => ({ status: 'awaiting_release' }))
    const now = Date.now()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, startedAt: now, expiresAt: now + 60_000 }))

    const mounted = await mountReturn()
    await flushPromises()

    expect(claim).toHaveBeenCalledOnce()
    expect(mounted.result.awaitingRelease.value).toBe(true)
    expect(mounted.result.notArrived.value).toBe(false)
    await mounted.wrapper.unmount()
  })

  it('a conferência automática que volta vazia não fala por cima da pessoa', async () => {
    const now = Date.now()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, startedAt: now, expiresAt: now + 60_000 }))

    const mounted = await mountReturn()
    await flushPromises()

    expect(claim).toHaveBeenCalledOnce()
    expect(mounted.result.notArrived.value).toBe(false)
    await mounted.wrapper.unmount()
  })

  it('restaura a demora sem pedir que a pessoa envie outra mensagem', async () => {
    const now = Date.now()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      version: 1,
      startedAt: now - 60_000,
      expiresAt: now + 60_000
    }))

    const mounted = await mountReturn()
    await flushPromises()

    expect(mounted.result.state.value).toBe('slow')
    await mounted.wrapper.unmount()
  })

  it('não consulta quando o visibilitychange é a saída para o WhatsApp', async () => {
    const mounted = await mountReturn()
    mounted.result.arm()
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })

    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()

    expect(claim).not.toHaveBeenCalled()
    await mounted.wrapper.unmount()
  })

  it('restaura a expiração explicitamente, em vez de apagar o contexto', async () => {
    const now = Date.now()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      version: 1,
      startedAt: now - 11 * 60_000,
      expiresAt: now - 60_000
    }))

    const mounted = await mountReturn()

    expect(mounted.result.state.value).toBe('expired')
    expect(localStorage.getItem(STORAGE_KEY)).not.toBeNull()
    await mounted.wrapper.unmount()
  })

  it('encerra a espera e limpa a persistência quando o login chega', async () => {
    claim = vi.fn(async () => ({ status: 'done', is_authenticated: true }))
    const mounted = await mountReturn()
    mounted.result.arm()

    await mounted.result.checkNow()

    expect(claim).toHaveBeenCalledOnce()
    expect(mounted.onDone).toHaveBeenCalledOnce()
    expect(mounted.result.state.value).toBe('idle')
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull()
    await mounted.wrapper.unmount()
  })

  it('o aviso por SSE faz a tela na espera entrar na hora, sem esperar o poll (#3810)', async () => {
    claim = vi.fn(async () => ({ status: 'done', is_authenticated: true }))
    const mounted = await mountReturn()
    expect(FakeEventSource.instances).toHaveLength(0)

    mounted.result.arm()
    expect(FakeEventSource.instances).toHaveLength(1)
    const stream = FakeEventSource.instances[0]!
    expect(stream.url).toMatch(/\/sse\/entrar$/)
    expect(claim).not.toHaveBeenCalled()

    stream.emit('login-wait')
    // Menos de 1 s: o primeiro poll só sairia em 4 s, então quem entra aqui é o aviso.
    await vi.waitFor(() => expect(mounted.onDone).toHaveBeenCalledOnce(), { timeout: 1000 })

    expect(claim).toHaveBeenCalledOnce()
    expect(mounted.result.state.value).toBe('idle')
    expect(stream.closed).toBe(true)
    await mounted.wrapper.unmount()
  })

  it('o aviso que chega com a aba escondida espera a volta, e a espera restaurada também ouve', async () => {
    const now = Date.now()
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ version: 1, startedAt: now, expiresAt: now + 60_000 }))
    const mounted = await mountReturn()
    await flushPromises()
    expect(claim).toHaveBeenCalledOnce()
    expect(FakeEventSource.instances).toHaveLength(1)

    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
    FakeEventSource.instances[0]!.emit('login-wait')
    await flushPromises()
    expect(claim).toHaveBeenCalledOnce()

    mounted.result.stop()
    expect(FakeEventSource.instances[0]!.closed).toBe(true)
    await mounted.wrapper.unmount()
  })

  it('o aviso que cai com uma conferência no meio confere de novo assim que ela termina', async () => {
    let release!: (value: { status: string }) => void
    claim = vi.fn()
      .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
      .mockImplementation(async () => ({ status: 'done', is_authenticated: true }))
    const mounted = await mountReturn()
    mounted.result.arm()
    const stream = FakeEventSource.instances[0]!

    stream.emit('login-wait')
    await vi.waitFor(() => expect(claim).toHaveBeenCalledOnce(), { timeout: 1000 })
    // O toque em "Liberar" chega com a conferência da mensagem ainda em voo.
    stream.emit('login-wait')
    release({ status: 'awaiting_release' })

    await vi.waitFor(() => expect(mounted.onDone).toHaveBeenCalledOnce(), { timeout: 1000 })
    expect(claim).toHaveBeenCalledTimes(2)
    await mounted.wrapper.unmount()
  })

  it('a espera que expira fecha o stream', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      const mounted = await mountReturn()
      mounted.result.arm()
      const stream = FakeEventSource.instances[0]!
      expect(stream.closed).toBe(false)

      vi.setSystemTime(Date.now() + 11 * 60_000)
      await mounted.result.checkNow()

      expect(mounted.result.state.value).toBe('expired')
      expect(stream.closed).toBe(true)
      await mounted.wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })
})
