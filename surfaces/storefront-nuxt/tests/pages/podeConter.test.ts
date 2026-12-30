// "Pode conter" (contato na produção) não é "contém" nem é compatível (DEV-2026-1635): com o filtro
// ligado o item sai com contagem e motivo próprios, e volta por um gesto só dele, marcado.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import productContract from '../../../../contracts/projections/storefront_product_detail.json'
import MenuPage from '~/pages/menu.vue'
import ProductPage from '~/pages/produto/[sku].vue'
import MenuFavoritesShelf from '~/components/MenuFavoritesShelf.vue'

type Extra = Record<string, unknown>
const base = catalogContract.items.find(item => item.can_add_to_cart)!
const item = (sku: string, extra: Extra = {}) => ({
  ...base, sku, slug: sku, name: sku, choice_group: null, allergens_status: 'informed', dietary_answer: 'free', dietary_warnings: [], dietary_may_contain: [], ...extra
})
const traces = (names: string[], extra: Extra = {}) => ({
  dietary_answer: 'may_contain', dietary_warnings: names.map(name => `Pode conter ${name}`), dietary_may_contain: names, ...extra
})
const AGUA = item('AGUA-CONFERIDA')
const LEITE = item('BOLO-COM-LEITE', { dietary_answer: 'contains', dietary_warnings: ['Contém lactose', 'Pode conter glúten'] })
const PAO = item('PAO-DA-FORMA', traces(['leite']))
const BRIOCHE = item('BRIOCHE-SEM-LISTA', traces(['leite', 'glúten'], { allergens_status: 'unknown', dietary_missing: ['Alérgenos não informados'] }))
const SUCO = item('SUCO-NUNCA-INFORMADO', { dietary_answer: 'unknown', allergens_status: 'unknown', dietary_missing: ['Alérgenos não informados'] })

let items: Extra[] = []
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract, has_food_restrictions: true,
    items,
    sections: [{ ref: 'tudo', label: 'Do dia', icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: items.map(entry => entry.sku) }],
    days: null
  }
}))
registerEndpoint('/api/v1/account/favorites/', () => ({ items }))
registerEndpoint('/api/v1/storefront/products/PAO/', () => ({
  product: {
    ...productContract, sku: 'PAO', slug: 'PAO', promise: null, fomo_badges: [], ingredients_text: null, trace_notice: '',
    allergen: { allergens: ['glúten'], dietary_info: [], serves: null, has_any: true }, allergens_notice: '',
    may_contain_notice: 'Pode conter: soja.'
  },
  cart: null
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => clearNuxtData())
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

async function openFiltered (list: Extra[]) {
  items = list
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThan(0))
  await page.find('[data-menu-dietary-filter] [role="switch"]').trigger('click')
  await flushPromises()
  return page
}
type Page = Awaited<ReturnType<typeof openFiltered>>
const onScreen = (page: Page) => page.findAll('[data-menu-section-ref]').map(section => section.text()).join(' ')
const card = (page: Page) => page.find('[data-menu-dietary-filter]').text()
const gesture = (page: Page) => page.find('[data-menu-dietary-may-contain]')

describe('cardápio: o que pode conter o que o cliente evita', () => {
  it('sai com o próprio motivo e volta só pelo próprio gesto', async () => {
    const page = await openFiltered([AGUA, LEITE, PAO, BRIOCHE, SUCO])
    expect(onScreen(page)).toContain('AGUA-CONFERIDA')
    expect(onScreen(page)).not.toMatch(/BOLO-COM-LEITE|PAO-DA-FORMA|BRIOCHE-SEM-LISTA|SUCO-NUNCA/)
    expect(card(page)).toContain('1 item escondido por conflitar com suas restrições.')
    expect(card(page)).toContain('2 itens escondidos porque podem conter leite ou glúten.')
    expect(card(page)).toContain('1 item escondido por falta de informação completa de alérgenos.')
    expect(gesture(page).text()).toBe('Ver itens que podem conter leite ou glúten')

    await gesture(page).trigger('click')
    await flushPromises()
    expect(onScreen(page)).toMatch(/PAO-DA-FORMA.*Pode conter leite/)
    // O que também não tem lista conferida volta dizendo as duas coisas.
    expect(onScreen(page)).toMatch(/BRIOCHE-SEM-LISTA.*Pode conter glúten.*Alérgenos não informados/)
    expect(onScreen(page)).not.toMatch(/BOLO-COM-LEITE|SUCO-NUNCA/)
    expect(card(page)).toContain('2 itens que podem conter leite ou glúten aparecem marcados.')

    await gesture(page).trigger('click')
    await flushPromises()
    expect(onScreen(page)).not.toContain('PAO-DA-FORMA')
  })

  it('o gesto do não informado não traz o que pode conter', async () => {
    const page = await openFiltered([AGUA, PAO, SUCO])
    expect(card(page)).toContain('1 item escondido porque pode conter leite.')
    await page.find('[data-menu-dietary-uninformed]').trigger('click')
    await flushPromises()
    expect(onScreen(page)).toContain('SUCO-NUNCA-INFORMADO')
    expect(onScreen(page)).not.toContain('PAO-DA-FORMA')
  })

  it('sem o dado, a tela é a de antes', async () => {
    const page = await openFiltered([AGUA, item('PAO-COM-GLUTEN', { dietary_warnings: ['Contém glúten'] })])
    expect(card(page)).toContain('1 item escondido por conflitar com suas restrições.')
    expect(card(page)).not.toMatch(/pode(m)? conter/)
    expect(gesture(page).exists()).toBe(false)
  })

  it('a resposta antiga guardada, sem `dietary_answer`, nunca vira "não leva"', async () => {
    const old = [AGUA, LEITE, PAO, SUCO].map(({ dietary_answer: _answer, ...entry }) => entry)
    const page = await openFiltered(old)
    expect(onScreen(page)).not.toMatch(/AGUA-CONFERIDA|BOLO-COM-LEITE|PAO-DA-FORMA|SUCO-NUNCA-INFORMADO/)
    expect(card(page)).toContain('1 item escondido por conflitar com suas restrições.')
    expect(card(page)).toContain('2 itens escondidos por falta de informação completa de alérgenos.')
    expect(card(page)).not.toContain('Nenhum item desta lista conflita')

    await page.find('[data-menu-dietary-uninformed]').trigger('click')
    await flushPromises()
    expect(onScreen(page)).toContain('AGUA-CONFERIDA')
  })
})

it('"Seus favoritos" seguem o mesmo filtro e o mesmo gesto', async () => {
  items = [AGUA, LEITE, PAO]
  const { useShopSession } = await import('~/composables/useShopSession')
  useShopSession().setFromAuthSession({ is_authenticated: true, customer_name: 'Ana', customer_phone: '43999' })
  const shelf = await mountSuspended(MenuFavoritesShelf, { props: { active: true, hideDietaryWarnings: true, showUninformed: true } })
  mounted.push(shelf)
  await vi.waitFor(() => expect(shelf.text()).toContain('AGUA-CONFERIDA'))
  expect(shelf.text()).not.toMatch(/PAO-DA-FORMA|BOLO-COM-LEITE/)
  await shelf.setProps({ showMayContain: true })
  expect(shelf.text()).toContain('Pode conter leite')
  expect(shelf.text()).not.toContain('BOLO-COM-LEITE')
  useShopSession().reset()
})

it('página do produto: "Pode conter" tem linha própria, separada do que contém', async () => {
  const page = await mountSuspended(ProductPage, { route: '/produto/PAO', attachTo: document.body })
  mounted.push(page)
  await vi.waitFor(() => expect(page.find('h1').exists()).toBe(true))
  await page.findAll('button').find(button => button.text().includes('Ingredientes e restrições'))?.trigger('click')
  await flushPromises()
  const lines = page.findAll('p').map(line => line.text())
  expect(lines).toContain('Alérgenos: glúten')
  expect(lines).toContain('Pode conter: soja.')
})
