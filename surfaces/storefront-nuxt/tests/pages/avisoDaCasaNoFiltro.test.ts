// "Compatível" lê a composição do item; o contato na produção quem diz é o aviso geral da casa.
// Com o filtro de restrições ligado, o aviso do cadastro da loja acompanha o resultado.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import catalogContract from '../../../../contracts/projections/storefront_catalog.json'
import MenuPage from '~/pages/menu.vue'

const [first, second] = catalogContract.items
const items = [
  { ...first, allergens_status: 'informed', dietary_answer: 'free', dietary_warnings: [] },
  { ...second, allergens_status: 'informed', dietary_answer: 'contains', dietary_warnings: ['Contém glúten'] }
]
const NOTICE = 'Produzido em cozinha compartilhada, pode conter traços de soja.'
let notice = ''
registerEndpoint('/api/v1/storefront/catalog/', () => ({
  catalog: { ...catalogContract, has_food_restrictions: true, items, days: null, food_safety_notice: notice }
}))

let mounted: { unmount: () => void } | null = null
beforeEach(() => clearNuxtData())
afterEach(() => { mounted?.unmount(); mounted = null; document.body.innerHTML = '' })

async function openCard (text: string) {
  notice = text
  const page = await mountSuspended(MenuPage, { global: { stubs: { MenuFavoritesShelf: true } } })
  mounted = page
  await vi.waitFor(() => expect(page.find('[data-menu-dietary-filter]').exists()).toBe(true))
  const card = page.find('[data-menu-dietary-filter]')
  const toggle = async () => { await card.find('[role="switch"]').trigger('click'); await flushPromises() }
  return { card, toggle }
}

describe('aviso geral da casa no filtro de restrições', () => {
  it('aparece com o resultado do filtro e sai quando ele é desligado', async () => {
    const { card, toggle } = await openCard(NOTICE)
    expect(card.text()).not.toContain(NOTICE)
    await toggle()
    expect(card.text()).toContain(NOTICE)
    await toggle()
    expect(card.text()).not.toContain(NOTICE)
  })

  it('a casa sem aviso cadastrado não ganha parágrafo vazio; a ressalva do filtro continua', async () => {
    const { card, toggle } = await openCard('')
    await toggle()
    expect(card.find('[data-menu-food-safety-notice]').exists()).toBe(false)
    expect(card.text()).toContain('Não garante ausência de alérgenos ou contaminação cruzada.')
  })
})
