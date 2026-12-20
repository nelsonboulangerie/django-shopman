import { describe, expect, it, vi } from 'vitest'
import type { $Fetch } from 'ofetch'
import { publicTwinPath } from '../server/utils/djangoProxy'
import { ssrProjectionPath } from '../server/utils/ssrRead'
import { reuseSsrRead } from '../shared/utils/ssrRead'
import type { StorefrontSsrRead } from '../shared/types/ssrRead'

// DEV-2026-1462. O Google marcou /produto/BGG como soft 404: para o robô, a página de
// produto tinha só o texto do produto, porque "Você também pode gostar" chegava por
// XHR em /api/, que o robots.txt fecha. As sugestões passam a sair no HTML do
// servidor, pela mesma leitura antecipada do produto e em paralelo com ela.
describe('as sugestões do produto saem no HTML do servidor', () => {
  it('a visita a /produto/<sku> antecipa as sugestões junto do produto, pela gêmea pública', () => {
    const projection = ssrProjectionPath('/produto/BGG')!
    expect(projection.path).toBe('/api/v1/storefront/products/BGG/')
    expect(projection).toHaveProperty('secondaryPath', '/api/v1/storefront/products/BGG/recommendations/')
    const rail = (projection as { secondaryPath?: string }).secondaryPath!
    // A leitura antecipada é a mesma que o BFF já serve ao anônimo, cacheável na borda.
    expect(publicTwinPath('GET', rail, undefined, false)).toBe('/api/v1/storefront/public/products/BGG/recommendations/')
    expect(ssrProjectionPath('/loja/produto/BGG', '/loja/')).toHaveProperty('secondaryPath', '/loja/api/v1/storefront/products/BGG/recommendations/')
  })

  it('a leitura das sugestões no SSR reaproveita a antecipada, sem outro GET', async () => {
    const railPayload = { recommendations: { sku: 'BGG', heading: 'Você também pode gostar', items: [] } }
    const state: StorefrontSsrRead = {
      id: 'visita-a', route: 'product', startedAt: 0, reads: [],
      primaryPath: '/api/v1/storefront/products/BGG/', primary: Promise.resolve({ product: { sku: 'BGG' } }),
      secondaryPath: '/api/v1/storefront/products/BGG/recommendations/', secondary: Promise.resolve(railPayload)
    }
    const transport = vi.fn().mockResolvedValue({ outra: true })
    const fetch = reuseSsrRead(state, transport as unknown as $Fetch)!

    expect(await fetch(state.secondaryPath!, { credentials: 'include' })).toBe(railPayload)
    expect(transport).not.toHaveBeenCalled()
    // Outra leitura, ou a mesma com sessão, não leva a resposta antecipada.
    await fetch(state.secondaryPath!, { headers: { cookie: 'sessionid=a' } })
    await fetch('/api/v1/storefront/products/OUTRO/recommendations/')
    expect(transport).toHaveBeenCalledTimes(2)
  })
})
