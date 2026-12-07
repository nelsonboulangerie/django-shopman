// DEV-2026-199 (#4122): o cartão do cardápio comum mostra, antes do "+", o selo da
// promessa que não é de item pronto (DEV-2026-190). Os cards são os dos contratos
// compartilhados, que o servidor confere (`test_shared_projection_contracts.py`).
import { describe, expect, it } from 'vitest'
import { mountSuspended } from '@nuxt/test-utils/runtime'

import catalogContractJson from '../../../../contracts/projections/storefront_catalog.json'
import catalogDayContractJson from '../../../../contracts/projections/storefront_catalog_day.json'
import ProductListItem from '~/components/ProductListItem.vue'
import type { CatalogItemProjection, CatalogProjection } from '~/types/shopman'

function paoFrom (contract: unknown): CatalogItemProjection {
  return (contract as CatalogProjection).items.find(entry => entry.sku === 'PAO-CONTRATO') as CatalogItemProjection
}

// Cardápio comum: promessa `ready`. Dia escolhido: a fornada de amanhã que o servidor escreveu.
const ready = paoFrom(catalogContractJson)
const future = paoFrom(catalogDayContractJson)

// Sem MENU_DAY_KEY: cardápio comum. O texto de `[data-product-badges]`, ou null sem selo.
async function badgeText (item: CatalogItemProjection): Promise<string | null> {
  const card = await mountSuspended(ProductListItem, {
    props: { item },
    global: { stubs: { CartQuantityAction: true, StockNotifyButton: true } }
  })
  const badges = card.find('[data-product-badges]')
  const text = badges.exists() ? badges.text() : null
  card.unmount()
  return text
}

describe('o selo da promessa no cartão do cardápio comum', () => {
  it('fornada de amanhã, como o servidor a escreve: "Disponível amanhã"', async () => {
    expect(future.availability).toBe('available')
    expect(future.promise?.kind).toBe('batch')
    expect(await badgeText(future)).toBe('Disponível amanhã')
  })

  it('encomenda de amanhã: "Disponível amanhã"', async () => {
    expect(await badgeText({ ...future, promise: { ...future.promise!, kind: 'preorder' } })).toBe('Disponível amanhã')
  })

  it('fornada de hoje às 15h: "Disponível a partir das 15h"', async () => {
    expect(await badgeText({ ...future, promise: { ...future.promise!, ready_at: '15:00', day_label: 'hoje' } }))
      .toBe('Disponível a partir das 15h')
  })

  it('item pronto, como o servidor o escreve: sem selo', async () => {
    expect(ready.availability).toBe('available')
    expect(ready.promise?.kind).toBe('ready')
    expect(await badgeText(ready)).toBeNull()
  })

  it('item sem promessa: sem selo', async () => {
    expect(await badgeText({ ...ready, promise: null })).toBeNull()
  })
})
