import { createApp, eventHandler, toWebHandler } from 'h3'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { servePublicMedia } from '../server/utils/publicMedia'

const PHOTO = new Uint8Array([0xff, 0xd8, 0x00, 0x80, 0xff])
const FOREVER = 'public, max-age=31536000, immutable'
const upstream = vi.fn()
afterEach(() => vi.unstubAllGlobals())

async function open (path: string, answer: () => Response = () => new Response(PHOTO, { headers: { 'content-type': 'image/jpeg', 'cache-control': FOREVER } })) {
  vi.stubGlobal('useRuntimeConfig', () => ({ djangoBaseUrl: 'http://django.test' }))
  upstream.mockReset().mockImplementation(async () => answer())
  vi.stubGlobal('fetch', upstream)
  return toWebHandler(createApp().use(eventHandler(servePublicMedia)))(new Request(`http://store.test${path}`, { headers: { cookie: 'sessionid=x' } }))
}

describe('a foto enviada pela equipe', () => {
  it('sai com os mesmos bytes e o prazo de guarda que o Django disse, sem levar o cookie', async () => {
    const response = await open('/media/products/p%C3%A3o-1.jpg?x=1')
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(PHOTO)
    expect(response.headers.get('content-type')).toBe('image/jpeg')
    expect(response.headers.get('cache-control')).toBe(FOREVER)
    expect(response.headers.get('content-security-policy')).toContain('sandbox')
    expect(upstream.mock.calls[0]?.[0]).toBe('http://django.test/api/v1/storefront/media/products/p%C3%A3o-1.jpg')
    expect(upstream.mock.calls[0]?.[1].headers).toBeUndefined()
  })

  it('falha não fica guardada na borda', async () => {
    const missing = await open('/media/products/nada.jpg', () => new Response('{}', { status: 404, headers: { 'cache-control': FOREVER } }))
    expect([missing.status, missing.headers.get('cache-control')]).toEqual([404, 'no-store'])
    const down = await open('/media/products/a.jpg', () => { throw new Error('sem rede') })
    expect([down.status, down.headers.get('cache-control')]).toEqual([502, 'no-store'])
  })

  it('não sai da pasta de fotos', async () => {
    const response = await open('/media/products/%252e%252e/%252e%252e/backstage/pos/')
    expect(response.status).toBe(404)
    expect(upstream).not.toHaveBeenCalled()
  })
})
