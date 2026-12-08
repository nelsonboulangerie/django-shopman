// Aceite pendente da DEV-2026-262, tarefa 2 (#3590): no celular, quando o cartão de Adicionar
// não cabe (a régua da sacola, `useActionDockFit`), ele dobra e a ação aparece ao lado do preço.
import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, mockNuxtImport, registerEndpoint } from '@nuxt/test-utils/runtime'

import ProductPage from '~/pages/produto/[sku].vue'
import productContract from '../../../../contracts/projections/storefront_product_detail.json'

const { floats } = vi.hoisted(() => ({ floats: { current: null as null | { value: boolean } } }))
mockNuxtImport('useActionDockFit', () => () => floats.current)

let overrides: Record<string, unknown> = {}
registerEndpoint('/api/v1/storefront/products/PAO/', () => ({
  product: { ...productContract, sku: 'PAO', slug: 'PAO', promise: null, fomo_badges: [], ...overrides },
  cart: null
}))

let mounted: { unmount: () => void } | null = null
async function openProduct (fits: boolean, extra: Record<string, unknown> = {}) {
  floats.current = ref(fits)
  overrides = extra
  clearNuxtData()
  const page = await mountSuspended(ProductPage, { route: '/produto/PAO', attachTo: document.body })
  await vi.waitFor(() => expect(page.find('h1').exists()).toBe(true))
  await flushPromises()
  mounted = page
  return page
}

const classesOf = (el: Element) => (el as HTMLElement).classList
afterEach(() => { mounted?.unmount(); mounted = null; document.body.innerHTML = '' })

describe('cartão de Adicionar do produto (#3590)', () => {
  it('cabe: o cartão flutua como obstáculo e a ação do preço fica só do md para cima', async () => {
    const page = await openProduct(true)
    const dock = page.find('.shop-action-dock')
    expect(dock.exists()).toBe(true)
    expect(classesOf(dock.element).contains('shop-action-dock--folded')).toBe(false)
    expect(dock.attributes('data-focus-obstruction')).toBe('')
    const inline = page.find('[data-pdp-inline-action]')
    expect(inline.exists(), 'a ação ao lado do preço').toBe(true)
    expect(classesOf(inline.element).contains('hidden')).toBe(true)
    expect(classesOf(inline.element).contains('md:block')).toBe(true)
    expect(dock.attributes('data-x11-exception')).toBeUndefined()
  })

  it('não cabe: o cartão dobra, deixa de ser obstáculo e a ação aparece ao lado do preço', async () => {
    const page = await openProduct(false)
    const dock = page.find('.shop-action-dock')
    expect(dock.exists()).toBe(true)
    expect(classesOf(dock.element).contains('shop-action-dock--folded')).toBe(true)
    expect(dock.attributes('data-focus-obstruction')).toBeUndefined()
    const inline = page.find('[data-pdp-inline-action]')
    expect(inline.exists(), 'a ação ao lado do preço').toBe(true)
    expect(classesOf(inline.element).contains('hidden')).toBe(false)
    expect(inline.find('button').text()).toContain('Adicionar')
    expect(dock.attributes('data-x11-exception')).toBeUndefined()
  })

  it('a fonte volta ao normal: o cartão volta e a ação do preço volta a hidden md:block', async () => {
    const page = await openProduct(false)
    expect(classesOf(page.find('.shop-action-dock').element).contains('shop-action-dock--folded')).toBe(true)
    floats.current!.value = true
    await flushPromises()
    const dock = page.find('.shop-action-dock')
    expect(classesOf(dock.element).contains('shop-action-dock--folded')).toBe(false)
    expect(dock.attributes('data-focus-obstruction')).toBe('')
    const inline = page.find('[data-pdp-inline-action]')
    expect(inline.exists(), 'a ação ao lado do preço').toBe(true)
    expect(classesOf(inline.element).contains('hidden')).toBe(true)
    expect(classesOf(inline.element).contains('md:block')).toBe(true)
  })

  it('indisponível com aviso e sem caber: o aviso de volta aparece ao lado do preço', async () => {
    const page = await openProduct(false, { can_add_to_cart: false, is_notifiable: true })
    const inline = page.find('[data-pdp-inline-action]')
    expect(inline.exists(), 'a ação ao lado do preço').toBe(true)
    expect(classesOf(inline.element).contains('hidden')).toBe(false)
    expect(inline.findComponent({ name: 'StockNotifyButton' }).exists()).toBe(true)
    expect(page.find('.shop-action-dock').attributes('data-x11-exception')).toBeUndefined()
  })

  it('indisponível sem aviso e sem caber: "Ver itens parecidos" aparece ao lado do preço', async () => {
    const page = await openProduct(false, { can_add_to_cart: false, is_notifiable: false })
    const inline = page.find('[data-pdp-inline-action]')
    expect(inline.exists(), 'a ação ao lado do preço').toBe(true)
    expect(classesOf(inline.element).contains('hidden')).toBe(false)
    expect(inline.text()).toContain('Ver itens parecidos')
    expect(page.find('.shop-action-dock').attributes('data-x11-exception')).toBeUndefined()
  })
})
