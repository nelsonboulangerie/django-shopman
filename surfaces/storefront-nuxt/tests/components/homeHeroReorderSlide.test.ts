// A recompra no carrossel da home (dono, 01/12): "a posição já é do carrossel", então a
// pergunta "Quer repetir seu último pedido?" é o PRIMEIRO slide, no molde dos outros,
// e não um cartão no topo. O título já cumprimenta pelo nome: a saudação não se repete
// em outro slide (#3496). No aniversário, a festa vem primeiro e a recompra logo depois.
import { describe, expect, it } from 'vitest'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import HomeHeroThing from '~/components/HomeHeroThing.vue'
import type { HomeProjection } from '~/types/shopman'

function copy (title = '', message = '') {
  return { title, message }
}

function home ({ birthday = false } = {}): HomeProjection {
  return {
    omotenashi: { customer_name: 'João', greeting_with_name: 'Boa tarde, João', is_birthday: birthday },
    shop: { brand_name: 'Nelson Boulangerie', tagline: 'Padaria Artesanal', description: '' },
    hero_copy: new Proxy({}, { get: () => copy() }),
    ordering: { state: 'now', next_date: null, day_label: '' }
  } as unknown as HomeProjection
}

const REORDER = {
  title: 'Quer repetir seu último pedido, João?',
  plainTitle: 'Quer repetir seu último pedido?',
  items: [{ sku: 'CRO', name: 'Croissant', qty: 2 }, { sku: 'BAG', name: 'Baguete', qty: 1 }],
  pending: false
}

async function mountHero (props: Record<string, unknown>) {
  return mountSuspended(HomeHeroThing, {
    props: { home: home(), primaryAction: null, statusOpen: true, statusLabel: 'Aberto', ...props }
  })
}

describe('a recompra é o primeiro slide do carrossel', () => {
  it('sem recompra, o primeiro slide é a saudação de sempre', async () => {
    const hero = await mountHero({})
    expect(hero.find('h2').attributes('aria-label')).toBe('Boa tarde, João.')
    expect(hero.find('[data-hero-reorder]').exists()).toBe(false)
  })

  it('com recompra, ela abre o carrossel no lugar da saudação, com os itens e o gesto', async () => {
    const hero = await mountHero({ reorder: REORDER })
    expect(hero.find('h2').attributes('aria-label')).toBe(REORDER.title)
    expect(hero.text()).toContain('2× Croissant · 1× Baguete')
    expect(hero.find('[data-hero-reorder]').text()).toBe('Repetir pedido')
    expect(hero.find('a[href="/menu"]').text()).toBe('Novo pedido')
    // O mesmo número de slides: a recompra ocupa o lugar da saudação, não soma um.
    expect(hero.findAll('[role="tab"]')).toHaveLength(3)

    await hero.find('[data-hero-reorder]').trigger('click')
    expect(hero.emitted('reorder')).toHaveLength(1)
  })

  it('no aniversário, a festa abre e a recompra vem logo depois, sem repetir o nome', async () => {
    const hero = await mountSuspended(HomeHeroThing, {
      props: { home: home({ birthday: true }), primaryAction: null, statusOpen: true, reorder: REORDER }
    })
    expect(hero.find('h2').attributes('aria-label')).toContain('João')
    await hero.findAll('[role="tab"]')[1]!.trigger('click')
    expect(hero.find('h2').attributes('aria-label')).toBe(REORDER.plainTitle)
  })
})
