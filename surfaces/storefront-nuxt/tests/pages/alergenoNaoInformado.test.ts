// Alérgeno nunca informado não é "conferido e sem alérgenos" (#5851). Com o filtro de
// preferências ligado, só fica o item sem conflito e com a lista conferida; o que saiu por
// falta de informação é contado e volta por um gesto, marcado. A página do produto diz o que falta.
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
const MISSING: Record<string, string[]> = { informed: [], partial: ['Lista de alérgenos incompleta'], unknown: ['Alérgenos não informados'] }
const item = (sku: string, allergens_status: string, extra: Extra = {}) => ({
  ...base, sku, slug: sku, name: sku, choice_group: null, allergens_status, dietary_missing: MISSING[allergens_status],
  dietary_answer: allergens_status === 'informed' ? 'free' : 'unknown', ...extra
})
const AGUA = item('AGUA-CONFERIDA', 'informed')
const PAO = item('PAO-COM-GLUTEN', 'informed', { allergens: ['glúten'], dietary_answer: 'contains', dietary_warnings: ['Contém glúten'] })
const SUCO = item('SUCO-NUNCA-INFORMADO', 'unknown')
const BOLO = item('BOLO-DA-FICHA', 'partial', { allergens: ['leite'] })
const CHAS = ['CHA-UM', 'CHA-DOIS'].map(sku => item(sku, 'unknown', { choice_group: 'Chás da estante' }))

let items: Extra[] = []
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: {
    ...catalogContract, has_food_restrictions: items.some(entry => entry.dietary_warnings.length > 0),
    items,
    sections: [{ ref: 'tudo', label: 'Do dia', icon: '', description: '', category: null, dynamic_ref: null, is_dynamic: false, skus: items.map(entry => entry.sku) }],
    days: null
  }
}))
registerEndpoint('/api/v1/account/favorites/', () => ({ items }))
let product: Extra = {}
registerEndpoint('/api/v1/storefront/products/PAO/', () => ({
  product: { ...productContract, sku: 'PAO', slug: 'PAO', promise: null, fomo_badges: [], ...product },
  cart: null
}))

const mounted: Array<{ unmount: () => void }> = []
beforeEach(() => clearNuxtData())
afterEach(() => { while (mounted.length) mounted.pop()!.unmount(); document.body.innerHTML = '' })

async function openMenu (list: Extra[]) {
  items = list
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted.push(page)
  await vi.waitFor(() => expect(page.findAll('[data-menu-section-ref]').length).toBeGreaterThan(0))
  await flushPromises()
  return page
}
const onScreen = (page: Awaited<ReturnType<typeof openMenu>>) =>
  page.findAll('[data-menu-section-ref]').map(section => section.text()).join(' ')
const filterCard = (page: Awaited<ReturnType<typeof openMenu>>) => page.find('[data-menu-dietary-filter]')
async function turnOn (page: Awaited<ReturnType<typeof openMenu>>) {
  await filterCard(page).find('[role="switch"]').trigger('click')
  await flushPromises()
}

describe('cardápio: "Só compatível com minhas preferências"', () => {
  it('o item sem lista conferida sai, é contado, e volta marcado pelo gesto', async () => {
    const page = await openMenu([AGUA, PAO, SUCO, BOLO, ...CHAS])
    await turnOn(page)

    expect(onScreen(page)).toContain('AGUA-CONFERIDA')
    for (const gone of ['PAO-COM-GLUTEN', 'SUCO-NUNCA-INFORMADO', 'BOLO-DA-FICHA', 'Chás da estante']) {
      expect(onScreen(page)).not.toContain(gone)
    }
    expect(filterCard(page).text()).toContain('1 item escondido por conflitar com suas restrições.')
    expect(filterCard(page).text()).toContain('4 itens escondidos por falta de informação completa de alérgenos.')

    await filterCard(page).find('[data-menu-dietary-uninformed]').trigger('click')
    await flushPromises()
    expect(onScreen(page)).toContain('SUCO-NUNCA-INFORMADO')
    expect(onScreen(page)).toContain('BOLO-DA-FICHA')
    expect(onScreen(page)).not.toContain('PAO-COM-GLUTEN')
    expect(onScreen(page)).toContain('Lista de alérgenos incompleta')
    // O cartão de escolha em que nenhuma opção foi conferida também volta marcado.
    expect(page.find('[data-product-choice-group]').text()).toContain('Alérgenos não informados')
    expect(filterCard(page).text()).toContain('4 itens sem informação completa de alérgenos aparecem marcados.')

    await filterCard(page).find('[data-menu-dietary-uninformed]').trigger('click')
    await flushPromises()
    expect(onScreen(page)).not.toContain('SUCO-NUNCA-INFORMADO')
  })

  it('com a lista de todos conferida, só o conflito sai e não há gesto a oferecer', async () => {
    const page = await openMenu([AGUA, PAO])
    await turnOn(page)
    expect(onScreen(page)).toContain('AGUA-CONFERIDA')
    expect(onScreen(page)).not.toContain('PAO-COM-GLUTEN')
    expect(filterCard(page).text()).not.toContain('falta de informação')
    expect(page.find('[data-menu-dietary-uninformed]').exists()).toBe(false)
  })

  it('quem não marcou restrição vê o cardápio inteiro, sem chave e sem marca', async () => {
    const page = await openMenu([AGUA, SUCO, BOLO, ...CHAS].map(entry => ({ ...entry, dietary_missing: [] })))
    expect(filterCard(page).exists()).toBe(false)
    for (const name of ['AGUA-CONFERIDA', 'SUCO-NUNCA-INFORMADO', 'BOLO-DA-FICHA', 'Chás da estante']) {
      expect(onScreen(page)).toContain(name)
    }
    expect(onScreen(page)).not.toMatch(/não informados|incompleta/)
  })
})

describe('"Seus favoritos" seguem o mesmo filtro', () => {
  it('o favorito sem lista sai com o filtro e volta com o gesto', async () => {
    items = [AGUA, PAO, SUCO, BOLO]
    const { useShopSession } = await import('~/composables/useShopSession')
    useShopSession().setFromAuthSession({ is_authenticated: true, customer_name: 'Ana', customer_phone: '43999' })
    const shelf = await mountSuspended(MenuFavoritesShelf, { props: { active: true, hideDietaryWarnings: true } })
    mounted.push(shelf)
    await vi.waitFor(() => expect(shelf.text()).toContain('AGUA-CONFERIDA'))
    expect(shelf.text()).not.toContain('SUCO-NUNCA-INFORMADO')
    expect(shelf.text()).not.toContain('BOLO-DA-FICHA')

    await shelf.setProps({ showUninformed: true })
    expect(shelf.text()).toContain('SUCO-NUNCA-INFORMADO')
    expect(shelf.text()).not.toContain('PAO-COM-GLUTEN')
    useShopSession().reset()
  })
})

describe('página do produto: "Ingredientes e restrições"', () => {
  async function openRestrictions (extra: Extra) {
    product = extra
    const page = await mountSuspended(ProductPage, { route: '/produto/PAO', attachTo: document.body })
    mounted.push(page)
    await vi.waitFor(() => expect(page.find('h1').exists()).toBe(true))
    const trigger = page.findAll('button').find(button => button.text().includes('Ingredientes e restrições'))
    await trigger?.trigger('click')
    await flushPromises()
    return page
  }
  const NOTICE = 'Alérgenos: não informado. Pergunte à equipe.'

  it('nunca informado: a seção existe e diz que falta, mesmo sem mais nada a mostrar', async () => {
    const page = await openRestrictions({ allergen: null, ingredients_text: null, trace_notice: '', allergens_notice: NOTICE })
    expect(page.text()).toContain(NOTICE)
  })

  it('gravado e não revisado: mostra o que tem e completa com o que falta', async () => {
    const page = await openRestrictions({
      allergen: { allergens: ['glúten'], dietary_info: [], serves: null, has_any: true },
      allergens_notice: 'Outros alérgenos: não informado. Pergunte à equipe.'
    })
    expect(page.text()).toContain('Alérgenos: glúten')
    expect(page.text()).toContain('Outros alérgenos: não informado. Pergunte à equipe.')
  })

  it('conferido: nada é dito como faltando', async () => {
    const page = await openRestrictions({ allergens_notice: '', trace_notice: 'Produzimos em cozinha compartilhada.' })
    expect(page.text()).toContain('Produzimos em cozinha compartilhada.')
    expect(page.text()).not.toContain('não informado')
  })
})
