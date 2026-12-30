// Sem Ovo e Sem Soja (dono, 28/12/2026): o selo só aparece no item que tem, pode ter ou não informa o que o cliente evita,
// no cardápio, na página do produto e na sacola. A Conta diz quais marcas ainda não mudam o cardápio (#5868, #5958).
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import productContract from '../../../../contracts/projections/storefront_product_detail.json'
import CartUpsellRail from '~/components/CartUpsellRail.vue'
import MenuPage from '~/pages/menu.vue'
import PreferencesPage from '~/pages/conta/preferencias.vue'
import ProductPage from '~/pages/produto/[sku].vue'

const STATES = [
  { sku: 'TEM', dietary_answer: 'contains', dietary_warnings: ['Contém ovos'], dietary_missing: [], allergens_status: 'informed' },
  { sku: 'PODE-CONTER', dietary_answer: 'may_contain', dietary_warnings: ['Pode conter soja'], dietary_may_contain: ['soja'], dietary_missing: [], allergens_status: 'informed' },
  { sku: 'NAO-INFORMADO', dietary_answer: 'unknown', dietary_warnings: [], dietary_missing: ['Alérgenos não informados'], allergens_status: 'unknown' },
  { sku: 'NAO-TEM', dietary_answer: 'free', dietary_warnings: [], dietary_missing: [], allergens_status: 'informed' }
]
const BADGES: Record<string, string> = { TEM: 'Contém ovos', 'PODE-CONTER': 'Pode conter soja', 'NAO-INFORMADO': 'Alérgenos não informados' }
const ANY_BADGE = /Contém|Pode conter|não informad/

const base = catalogContract.items.find(item => item.can_add_to_cart)!
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract, has_food_restrictions: true, days: null,
    items: STATES.map(state => ({ ...base, slug: state.sku, name: state.sku, choice_group: null, dietary_may_contain: [], dietary_unknown: false, ...state })),
    sections: STATES.map(({ sku }) => ({ ref: sku, label: `Seção ${sku}`, icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: [sku] }))
  }
}))
for (const state of STATES) {
  registerEndpoint(`/api/v1/storefront/products/${state.sku}/`, () => ({
    product: { ...productContract, slug: state.sku, promise: null, fomo_badges: [], allergen: null, allergens_notice: '', may_contain_notice: '', ingredients_text: null, trace_notice: '', ...state },
    cart: null
  }))
}
const pref = (key: string, label: string, changes_menu: boolean) => ({ key, label, is_active: false, changes_menu })
registerEndpoint('/api/v1/account/summary/', () => ({
  food_preferences: [pref('sem_ovo', 'Sem Ovo', true), pref('sem_soja', 'Sem Soja', true), pref('sem_acucar', 'Sem Açúcar', false)],
  notification_preferences: [], stock_alert_subscriptions: []
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => clearNuxtData())
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

function expectState (sku: string, text: string) {
  if (BADGES[sku]) expect(text).toContain(BADGES[sku])
  else expect(text).not.toMatch(ANY_BADGE)
}

it('no cardápio, sem ligar a chave, cada item diz o seu estado, e o conferido sem o alérgeno não diz nada', async () => {
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThanOrEqual(STATES.length))
  for (const { sku } of STATES) expectState(sku, page.find(`[data-menu-section-ref="${sku}"]`).text())
})

it.each(STATES.map(state => state.sku))('na página do produto: %s', async (sku) => {
  const page = await mountSuspended(ProductPage, { route: `/produto/${sku}` })
  mounted.push(page)
  await vi.waitFor(() => expect(page.find('h1').exists()).toBe(true))
  await flushPromises()
  expectState(sku, page.find('main').text())
})

it.each(STATES)('no item sugerido pela sacola: $sku', async (state) => {
  const rail = await mountSuspended(CartUpsellRail, { props: { upsell: { name: 'Item', unit_price_q: 800, price_display: 'R$ 8,00', image_url: null, ...state } } })
  mounted.push(rail)
  expectState(state.sku, rail.text())
})

it('a Conta oferece as duas e separa, com a frase, a que ainda não muda o cardápio', async () => {
  const page = await mountSuspended(PreferencesPage)
  mounted.push(page)
  await vi.waitFor(() => expect(page.find('#food-pref-sem_ovo').exists()).toBe(true))
  expect(page.find('#food-pref-sem_soja').exists()).toBe(true)
  const text = page.text()
  const note = text.indexOf('Ainda não mudam o cardápio. Guardamos para as próximas novidades.')
  expect(note).toBeGreaterThan(text.indexOf('Sem Soja'))
  expect(text.indexOf('Sem Açúcar')).toBeGreaterThan(note)
})
