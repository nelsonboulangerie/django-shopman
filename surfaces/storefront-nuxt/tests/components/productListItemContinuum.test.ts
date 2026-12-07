import { describe, expect, it } from 'vitest'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import catalogContractJson from '../../../../contracts/projections/storefront_catalog.json'
import catalogDayContractJson from '../../../../contracts/projections/storefront_catalog_day.json'
import ProductListItem from '~/components/ProductListItem.vue'
import type { CatalogItemProjection, CatalogProjection } from '~/types/shopman'

const item: CatalogItemProjection = {
  sku: 'PAO',
  slug: 'pao',
  name: 'Pão',
  short_description: 'Fermentação natural',
  image_url: null,
  category: 'Pães',
  tags: [],
  search_terms: [],
  quote: {
    qty: '1',
    listing_ref: 'web',
    list_unit_price_q: 0,
    list_line_total_q: 0,
    final_unit_price_q: 0,
    final_line_total_q: 0,
    adjustments: []
  },
  unit_weight_label: '500 g',
  availability: 'available',
  availability_label: '',
  can_add_to_cart: false,
  dietary_info: [],
  is_new: false,
  is_featured: false,
  qty_in_cart: 0,
  available_qty: null,
  allergens: [],
  is_paused: false,
  is_notifiable: false,
  is_notify_subscribed: false,
  is_favorite: false,
  dietary_warnings: [],
  category_color: null,
  category_icon: null
}

describe('ProductListItem com quadro estrutural Continuum', () => {
  it('explica a recorrência do aviso na listagem, antes de abrir o consentimento', async () => {
    const wrapper = await mountSuspended(ProductListItem, {
      props: { item: { ...item, availability: 'unavailable', is_notifiable: true } },
      global: { stubs: { StockNotifyButton: true } }
    })

    expect(wrapper.get('[data-stock-notify-recurrence]').text()).toBe('Avisos recorrentes pelo WhatsApp')
    expect(wrapper.get('stock-notify-button-stub').attributes('pill')).toBeDefined()
    wrapper.unmount()
  })

  it('não promete aviso antes de confirmar a disponibilidade nem para item não notificável', async () => {
    for (const props of [{ item, pending: false }, { item: { ...item, is_notifiable: true }, pending: true }]) {
      const wrapper = await mountSuspended(ProductListItem, { props, global: { stubs: { StockNotifyButton: true, CartQuantityAction: true } } })
      expect(wrapper.find('[data-stock-notify-recurrence]').exists()).toBe(false)
      wrapper.unmount()
    }
  })

  it('mostra o produto sem inventar preço, estoque ou gesto de compra', async () => {
    const wrapper = await mountSuspended(ProductListItem, {
      props: { item, pending: true }
    })

    expect(wrapper.text()).toContain('Pão')
    expect(wrapper.find('[aria-label="Confirmando preço e disponibilidade"]').exists()).toBe(true)
    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Não disponível agora')
  })
})

// DEV-2026-199 (#4122): o cartão do cardápio comum mostra, antes do "+", o selo da
// promessa que não é de item pronto (DEV-2026-190). Os cards são os PAO-CONTRATO dos
// contratos compartilhados, que o servidor confere (`test_shared_projection_contracts.py`).
function paoFrom (contract: unknown): CatalogItemProjection {
  return (contract as CatalogProjection).items.find(entry => entry.sku === 'PAO-CONTRATO') as CatalogItemProjection
}

// Cardápio comum: promessa `ready`. Dia escolhido: a fornada de amanhã que o servidor escreveu.
const ready = paoFrom(catalogContractJson)
const future = paoFrom(catalogDayContractJson)

// Sem MENU_DAY_KEY: cardápio comum. O texto de `[data-product-badges]`, ou null sem selo.
async function badgeText (card: CatalogItemProjection): Promise<string | null> {
  const wrapper = await mountSuspended(ProductListItem, {
    props: { item: card },
    global: { stubs: { CartQuantityAction: true, StockNotifyButton: true } }
  })
  const badges = wrapper.find('[data-product-badges]')
  const text = badges.exists() ? badges.text() : null
  wrapper.unmount()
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
