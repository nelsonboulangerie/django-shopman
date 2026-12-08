// Aceite pendente da DEV-2026-262, tarefa 1 (#3580): a faixa de fotos do produto recebe foco
// e nome, os pontos viram alvos de 24 px com o ponto de 8 px dentro, o alt sai sem travessão.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'

import ProductPage from '~/pages/produto/[sku].vue'
import { knownIssueOf } from '../../scripts/experience-compare.mjs'
import productContract from '../../../../contracts/projections/storefront_product_detail.json'

const NAME = 'Croissant do Contrato'
let gallery: string[] = ['/media/segunda.jpg']

registerEndpoint('/api/v1/storefront/products/PAO/', () => ({
  product: { ...productContract, sku: 'PAO', slug: 'PAO', promise: null, fomo_badges: [], image_url: '/media/primeira.jpg', gallery },
  cart: null
}))

let mounted: { unmount: () => void } | null = null
async function openProduct () {
  clearNuxtData()
  const page = await mountSuspended(ProductPage, { route: '/produto/PAO', attachTo: document.body })
  await vi.waitFor(() => expect(page.find('h1').exists()).toBe(true))
  await flushPromises()
  mounted = page
  return page
}

beforeEach(() => { gallery = ['/media/segunda.jpg'] })
afterEach(() => { mounted?.unmount(); mounted = null; document.body.innerHTML = '' })

describe('galeria do produto (#3580)', () => {
  it('a faixa de fotos tem nome, entra no Tab e mostra o contorno de foco', async () => {
    const page = await openProduct()
    const strip = page.find('[data-pdp-gallery]')
    expect(strip.exists(), 'a faixa de fotos existe').toBe(true)
    expect(strip.attributes('tabindex')).toBe('0')
    expect(strip.attributes('role')).toBe('group')
    expect(strip.attributes('aria-label')).toBe(`Fotos de ${NAME}`)
    const classes = (strip.element as HTMLElement).classList
    expect(classes.contains('focus-visible:outline-3')).toBe(true)
    expect(classes.contains('focus-visible:-outline-offset-3')).toBe(true)
    expect(classes.contains('focus-visible:outline-ring')).toBe(true)
    ;(strip.element as HTMLElement).focus()
    expect(document.activeElement).toBe(strip.element)
  })

  it('cada ponto é um alvo de 24 px com o ponto de 8 px dentro', async () => {
    const page = await openProduct()
    const dots = page.findAll('button[aria-label^="Ir para a foto"]')
    expect(dots.map(d => d.attributes('aria-label'))).toEqual(['Ir para a foto 1', 'Ir para a foto 2'])
    for (const dot of dots) {
      const classes = (dot.element as HTMLElement).classList
      expect(classes.contains('size-6')).toBe(true)
      expect(classes.contains('h-2')).toBe(false)
      expect(classes.contains('w-2')).toBe(false)
      const inner = dot.find('[data-pdp-gallery-dot]')
      expect(inner.exists(), 'o ponto desenhado dentro do botão').toBe(true)
      expect((inner.element as HTMLElement).classList.contains('size-2')).toBe(true)
    }
  })

  it('o alt das fotos sai com vírgula e a página não tem travessão', async () => {
    const page = await openProduct()
    const alts = page.findAll('[data-pdp-gallery] img').map(i => i.attributes('alt'))
    expect(alts).toEqual([`${NAME}, foto 1 de 2`, `${NAME}, foto 2 de 2`])
    expect(page.html().includes(String.fromCharCode(0x2014))).toBe(false)
  })

  it('o toque no segundo ponto troca a foto da vez', async () => {
    const page = await openProduct()
    const dots = page.findAll('button[aria-label^="Ir para a foto"]')
    expect(dots).toHaveLength(2)
    await dots[1]!.trigger('click')
    await flushPromises()
    const after = page.findAll('button[aria-label^="Ir para a foto"]')
    expect(after[1]!.attributes('aria-current')).toBe('true')
    expect(after[0]!.attributes('aria-current')).toBe('false')
  })

  it('com uma foto só não há faixa', async () => {
    gallery = []
    const page = await openProduct()
    expect(page.find('[data-pdp-gallery]').exists()).toBe(false)
  })

  it('a comparação A/B volta a tratar o axe da #3580 como achado novo', () => {
    expect(knownIssueOf('axe', '02-produto', { rule: 'scrollable-region-focusable' })).toBeNull()
    expect(knownIssueOf('axe', '02-produto', { rule: 'target-size' })).toBeNull()
  })
})
