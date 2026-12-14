// #3726: a observação do SSR chega às leituras da página no nuxt 4.7.
//
// Até o 4.6, o `useRequestFetch()` era o `event.$fetch`, e o plugin observava as
// leituras trocando esse fetch. Desde o 4.7 o nuxt monta um fetch próprio por visita,
// e a troca não chegava mais ao shell, ao site nem ao fallback do cardápio: o
// Server-Timing saía só com `ssr_primary`, e o log da falha do snapshot perdia a
// leitura canônica. O plugin agora deixa o observador na visita, e a página o pede
// (`useStorefrontRequestFetch`). O teste roda o plugin de verdade contra um evento H3.
import { IncomingMessage, ServerResponse } from 'node:http'
import { Socket } from 'node:net'
import { createEvent, getResponseHeader, type H3Event } from 'h3'
import { createFetch } from 'ofetch'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import type { StorefrontSsrRead } from '../shared/types/ssrRead'

vi.mock('nitropack/runtime', () => ({
  defineNitroPlugin: (plugin: unknown) => plugin,
  useRuntimeConfig: () => ({ app: { baseURL: '/' }, public: { continuumCatalogEnabled: true } })
}))

type Hook = (event: H3Event) => void
const hooks: Record<string, Hook> = {}

beforeAll(async () => {
  const plugin = (await import('../server/plugins/ssrRead')).default as unknown as (nitro: unknown) => void
  plugin({ hooks: { hook: (name: string, fn: Hook) => { hooks[name] = fn } } })
})

function menuEvent (): H3Event {
  const req = new IncomingMessage(new Socket())
  req.method = 'GET'
  req.url = '/menu'
  req.headers = { host: 'loja.test' }
  const event = createEvent(req, new ServerResponse(req))
  // O snapshot que o plugin antecipa: falha, como no contrato `continuumRead`.
  const snapshot = () => Promise.resolve(new Response('{}', { status: 503, headers: { 'content-type': 'application/json' } }))
  Object.assign(event, { $fetch: vi.fn(), fetch: vi.fn(snapshot) })
  return event
}

describe('observação do SSR do cardápio', () => {
  it('a leitura canônica que a página faz pelo fetch da visita entra no Server-Timing', async () => {
    const event = menuEvent()
    hooks.request!(event)
    const state = event.context.storefrontSsrRead as StorefrontSsrRead
    await state.primaryRaw?.catch(() => undefined)

    // O fetch que o nuxt 4.7 monta por visita, sem passar pelo `event.$fetch`.
    const canonical = () => Promise.resolve(new Response('{"catalog":{}}', { status: 200, headers: { 'content-type': 'application/json' } }))
    const requestFetch = createFetch({ fetch: vi.fn(canonical) })
    expect(state.observe, 'a visita não oferece o observador à página').toBeTypeOf('function')
    await state.observe!(requestFetch)('/api/v1/storefront/catalog/')

    hooks.beforeResponse!(event)
    expect(state.reads.map(read => [read.kind, read.statuses])).toEqual([['primary', [503]], ['fallback', [200]]])
    expect(String(getResponseHeader(event, 'server-timing'))).toMatch(/ssr_fallback;dur=/)
  })
})
