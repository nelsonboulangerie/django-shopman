// Quem marcou Vegetariano (#5861): o item com carne sai por conflito, e o que ninguém provou sai por falta
// de informação, contado, e volta marcado pelo gesto. "Alérgenos conferidos" não responde por dieta.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import MenuPage from '~/pages/menu.vue'

type Extra = Record<string, unknown>
const base = catalogContract.items.find(item => item.can_add_to_cart)!
const item = (sku: string, extra: Extra = {}) => ({
  ...base, sku, slug: sku, name: sku, choice_group: null, allergens_status: 'informed', dietary_answer: 'free', dietary_warnings: [], dietary_may_contain: [], dietary_unknown: false, ...extra
})
const all = [
  item('BAGUETE-VEGETAL'),
  item('CROQUE-COM-PRESUNTO', { dietary_answer: 'contains', dietary_warnings: ['Não é vegetariano'] }),
  item('CORNET-SEM-DIETA', { dietary_answer: 'unknown', dietary_unknown: true, dietary_missing: ['Dieta não informada'] }),
  item('CHA-SEM-NADA', { dietary_answer: 'unknown', dietary_unknown: true, allergens_status: 'unknown', dietary_missing: ['Dieta não informada', 'Alérgenos não informados'] })
]
let items = all
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract, has_food_restrictions: true,
    items,
    sections: [{ ref: 'tudo', label: 'Do dia', icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: items.map(entry => entry.sku) }],
    days: null
  }
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => { items = all; clearNuxtData() })
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

const openMenu = async () => {
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThan(0))
  return page
}

it('sem nenhum conflito, a chave aparece pelo item de dieta não informada', async () => {
  items = [all[0]!, all[2]!]
  expect((await openMenu()).find('[data-menu-dietary-filter]').exists()).toBe(true)
})

it('a carne sai por conflito, e a dieta que ninguém informou sai contada e volta marcada', async () => {
  const page = await openMenu()
  const onScreen = () => page.findAll('[data-menu-section-ref]').map(section => section.text()).join(' ')
  const card = () => page.find('[data-menu-dietary-filter]').text()
  expect(card()).toContain('sem alérgenos ou dieta conferidos')

  await page.find('[data-menu-dietary-filter] [role="switch"]').trigger('click')
  await flushPromises()
  expect(onScreen()).toContain('BAGUETE-VEGETAL')
  expect(onScreen()).not.toMatch(/CROQUE-COM-PRESUNTO|CORNET-SEM-DIETA|CHA-SEM-NADA/)
  expect(card()).toContain('1 item escondido por conflitar com suas restrições.')
  expect(card()).toContain('2 itens escondidos por falta de informação completa de alérgenos ou dieta.')

  await page.find('[data-menu-dietary-uninformed]').trigger('click')
  await flushPromises()
  expect(onScreen()).toContain('CORNET-SEM-DIETA')
  expect(onScreen()).toContain('CHA-SEM-NADA')
  expect(onScreen()).not.toContain('CROQUE-COM-PRESUNTO')
  expect(onScreen().match(/Dieta não informada/g)).toHaveLength(2)
  expect(onScreen().match(/Alérgenos não informados/g)).toHaveLength(1)
})
