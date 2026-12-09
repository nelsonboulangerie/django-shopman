// Rota SSE da espera da entrada pelo WhatsApp (#3810): /sse/entrar faz streaming do
// canal da sessão deste navegador no Django, pelo mesmo proxyEventStream da loja.
import { IncomingMessage, ServerResponse } from 'node:http'
import { Socket } from 'node:net'
import { createEvent } from 'h3'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const DJANGO = 'http://django.internal:8000'

describe('/sse/entrar — BFF do aviso da espera', () => {
  let calls: Array<{ url: string, options: any }>

  beforeEach(() => {
    calls = []
    vi.stubGlobal('defineEventHandler', (handler: unknown) => handler)
    vi.stubGlobal('useRuntimeConfig', () => ({ djangoBaseUrl: DJANGO }))
    vi.stubGlobal('fetch', vi.fn((url: string, options: any) => {
      calls.push({ url, options })
      return Promise.resolve({ ok: true, status: 200, body: new ReadableStream<Uint8Array>() })
    }))
  })

  it('faz streaming do endpoint de eventos da entrada com o cookie da sessão', async () => {
    const { default: handler } = await import('../server/routes/sse/entrar')
    const req = new IncomingMessage(new Socket())
    req.method = 'GET'
    req.url = '/sse/entrar'
    req.headers = { cookie: 'sessionid=s1' }
    const res = new ServerResponse(req)

    const result = await (handler as (event: unknown) => Promise<unknown>)(createEvent(req, res))

    expect(calls).toHaveLength(1)
    expect(calls[0]!.url).toBe(`${DJANGO}/api/v1/auth/whatsapp/events/`)
    expect(calls[0]!.options.headers.cookie).toBe('sessionid=s1')
    expect(result).toBeInstanceOf(ReadableStream)
    expect(res.getHeader('content-type')).toBe('text/event-stream')
  })
})
