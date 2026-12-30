// A chave "Só compatível com minhas preferências" (#5866): quem marcou restrição sempre a vê e consegue desligar,
// e quem não marcou nada não vê diferença. Item sem lista conferida nunca passa por compatível.
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import MenuPage from '~/pages/menu.vue'

const base = catalogContract.items.find(item => item.can_add_to_cart)!
const item = (sku: string, extra: Record<string, unknown> = {}) => ({
  ...base, sku, slug: sku, name: sku, choice_group: null, allergens_status: 'informed', dietary_answer: 'free', dietary_warnings: [], dietary_may_contain: [], dietary_unknown: false, ...extra
})
const bread = item('PAO-CONFERIDO')
const cake = item('BOLO-COM-LEITE', { dietary_answer: 'contains', dietary_warnings: ['Contém lactose'] })
const juice = item('SUCO-SEM-LISTA', { allergens_status: 'unknown', dietary_answer: 'unknown', dietary_missing: ['Alérgenos não informados'] })

let catalog = { items: [bread], has_food_restrictions: true } as { items: Array<ReturnType<typeof item>>, has_food_restrictions: boolean }
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract,
    ...catalog,
    sections: [{ ref: 'tudo', label: 'Do dia', icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: catalog.items.map(entry => entry.sku) }],
    days: null
  }
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => clearNuxtData())
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

async function openMenu (next: typeof catalog) {
  catalog = next
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThan(0))
  const press = async (selector: string) => {
    expect(page.find(selector).exists(), `${selector} na tela`).toBe(true)
    await page.find(selector).trigger('click')
    await flushPromises()
  }
  return {
    onScreen: () => page.findAll('[data-menu-section-ref]').map(section => section.text()).join(' '),
    card: () => page.find('[data-menu-dietary-filter]'),
    toggle: () => press('[data-menu-dietary-filter] [role="switch"]'),
    showUninformed: () => press('[data-menu-dietary-uninformed]'),
    reread: async (again: typeof catalog) => { catalog = again; await refreshNuxtData(); await flushPromises() }
  }
}

it('com a chave ligada, o cardápio relido sem conflito mantém a chave, a contagem e a saída', async () => {
  const menu = await openMenu({ items: [bread, cake, juice], has_food_restrictions: true })
  await menu.toggle()
  await menu.reread({ items: [bread, juice], has_food_restrictions: true })
  expect(menu.onScreen()).not.toMatch(/BOLO-COM-LEITE|SUCO-SEM-LISTA/)
  expect(menu.card().exists()).toBe(true)
  expect(menu.card().text()).toContain('1 item escondido por falta de informação completa de alérgenos')
  await menu.toggle()
  expect(menu.onScreen()).toContain('SUCO-SEM-LISTA')
})

it('sem conflito nenhum na lista, quem marcou restrição vê a chave, e o item sem lista sai contado e volta marcado', async () => {
  const menu = await openMenu({ items: [bread, juice], has_food_restrictions: true })
  expect(menu.card().exists()).toBe(true)
  await menu.toggle()
  expect(menu.onScreen()).toContain('PAO-CONFERIDO')
  expect(menu.onScreen()).not.toContain('SUCO-SEM-LISTA')
  await menu.showUninformed()
  expect(menu.onScreen()).toContain('SUCO-SEM-LISTA')
  expect(menu.onScreen()).toContain('Alérgenos não informados')
})

it('a restrição desmarcada com a chave ligada não a tira antes de o cliente desligar', async () => {
  const menu = await openMenu({ items: [bread, cake, juice], has_food_restrictions: true })
  await menu.toggle()
  await menu.reread({ items: [bread, juice], has_food_restrictions: false })
  expect(menu.card().exists()).toBe(true)
  await menu.toggle()
  expect(menu.onScreen()).toContain('SUCO-SEM-LISTA')
  expect(menu.card().exists()).toBe(false)
})

it('quem não marcou nada não vê a chave nem marca nenhuma', async () => {
  const menu = await openMenu({ items: [bread, { ...juice, dietary_missing: [] }], has_food_restrictions: false })
  expect(menu.card().exists()).toBe(false)
  expect(menu.onScreen()).toContain('SUCO-SEM-LISTA')
  expect(menu.onScreen()).not.toContain('Alérgenos não informados')
})

it('o cartão de escolha diz que alguma opção está sem informação, com a chave ligada ou não', async () => {
  const option = (sku: string, extra: Record<string, unknown> = {}) => item(sku, { choice_group: 'Sucos da casa', ...extra })
  const mixed = [option('SUCO-UVA', { allergens_status: 'partial', dietary_answer: 'unknown', dietary_missing: ['Lista de alérgenos incompleta'] }), option('SUCO-LARANJA', { allergens_status: 'unknown', dietary_answer: 'unknown', dietary_missing: ['Alérgenos não informados'] }), bread]
  const menu = await openMenu({ items: mixed, has_food_restrictions: true })
  expect(menu.onScreen()).toContain('Há opção sem informação completa')
  await menu.toggle()
  expect(menu.onScreen()).not.toContain('Sucos da casa')
  await menu.showUninformed()
  expect(menu.onScreen()).toContain('Sucos da casa')
  expect(menu.onScreen()).toContain('Há opção sem informação completa')
})
