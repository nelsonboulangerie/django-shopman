// Falhou a leitura das restrições do cliente (#5957): a loja diz que não sabe, a chave ligada não deixa item nenhum
// passar por compatível, e a Conta não mostra como desligado o que está marcado.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import MenuPage from '~/pages/menu.vue'
import PreferencesPage from '~/pages/conta/preferencias.vue'

const UNREAD = 'Não conseguimos ler suas restrições agora'
const base = catalogContract.items.find(item => item.can_add_to_cart)!
const item = (sku: string, unread: boolean) => ({
  ...base, sku, slug: sku, name: sku, choice_group: null, allergens_status: 'informed', dietary_may_contain: [], dietary_unknown: false,
  dietary_warnings: unread ? [UNREAD] : [], dietary_unread: unread, dietary_answer: unread ? 'unknown' : 'free'
})

let unread = true
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract,
    items: [item('BOLO-COM-LEITE', unread), item('PAO-CONFERIDO', unread)],
    has_food_restrictions: !unread,
    sections: [{ ref: 'tudo', label: 'Do dia', icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: ['BOLO-COM-LEITE', 'PAO-CONFERIDO'] }],
    days: null
  }
}))

let foodPreferences: Array<{ key: string, label: string, is_active: boolean }> = []
registerEndpoint('/api/v1/account/summary/', () => ({
  food_preferences: foodPreferences, notification_preferences: [], stock_alert_subscriptions: []
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => clearNuxtData())
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

async function openMenu () {
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThan(0))
  const press = async (selector: string) => {
    expect(page.find(selector).exists(), `${selector} na tela`).toBe(true)
    await page.find(selector).trigger('click')
    await flushPromises()
  }
  return {
    text: () => page.text(),
    onScreen: () => page.findAll('[data-menu-section-ref]').map(section => section.text()).join(' '),
    card: () => page.find('[data-menu-dietary-filter]'),
    toggle: () => press('[data-menu-dietary-filter] [role="switch"]'),
    showUninformed: () => press('[data-menu-dietary-uninformed]')
  }
}

it('sem ler as restrições, o cardápio diz isso, e a chave ligada não mostra item nenhum como compatível', async () => {
  unread = true
  const menu = await openMenu()
  expect(menu.card().exists(), 'o cartão que diz que não leu').toBe(true)
  expect(menu.card().text()).toContain(UNREAD)
  expect(menu.onScreen()).toContain(UNREAD)

  await menu.toggle()
  expect(menu.onScreen()).not.toMatch(/BOLO-COM-LEITE|PAO-CONFERIDO/)
  expect(menu.text()).toContain('nenhum item aparece como compatível')
  expect(menu.text()).not.toMatch(/Nenhum item desta lista conflita|por conflitar/)

  await menu.showUninformed()
  expect(menu.onScreen()).toContain('BOLO-COM-LEITE')
  expect(menu.onScreen()).toContain(UNREAD)
})

it('com a leitura de volta, a chave ligada mostra o item compatível e o aviso some', async () => {
  unread = true
  const menu = await openMenu()
  expect(menu.card().exists(), 'o cartão que diz que não leu').toBe(true)
  await menu.toggle()
  unread = false
  await refreshNuxtData()
  await flushPromises()
  expect(menu.onScreen()).toContain('PAO-CONFERIDO')
  expect(menu.text()).not.toContain(UNREAD)
})

it('a Conta diz que não leu as preferências, sem chave para tocar, e volta com as chaves', async () => {
  foodPreferences = []
  const page = await mountSuspended(PreferencesPage)
  mounted.push(page)
  await vi.waitFor(() => expect(page.text()).toContain('Preferências alimentares'))
  expect(page.text()).toContain('Não conseguimos ler suas preferências alimentares agora')
  expect(page.findAll('[id^="food-pref-"]')).toHaveLength(0)

  foodPreferences = [{ key: 'sem_lactose', label: 'Sem Lactose', is_active: true }]
  await refreshNuxtData()
  await flushPromises()
  expect(page.text()).not.toContain('Não conseguimos ler')
  expect(page.find('#food-pref-sem_lactose').attributes('aria-checked')).toBe('true')
})
