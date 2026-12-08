import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import MoreBelow from '~/components/MoreBelow.vue'

// A dica no DOM: aparece enquanto o fim do conteúdo não apareceu, some quando
// ele aparece, e flutua acima do que ocupa a base da tela.
//
// O IntersectionObserver é a fronteira com o browser — controlado à mão, para
// o teste dirigir "cheguei ao fim" em vez de torcer pelo layout do happy-dom.

type Entrada = { isIntersecting: boolean, boundingClientRect: { top: number }, rootBounds: { bottom: number } | null }
let entregar: ((entries: Entrada[]) => void) | null = null
let margemObservada = ''

beforeEach(() => {
  entregar = null
  margemObservada = ''
  vi.stubGlobal('IntersectionObserver', class {
    rootMargin: string
    constructor (cb: (entries: Entrada[]) => void, options?: IntersectionObserverInit) {
      entregar = cb
      this.rootMargin = options?.rootMargin || ''
      margemObservada = this.rootMargin
    }
    observe () {}
    disconnect () {}
  })
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {}
  }))
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

async function montar (alturaDoObstaculo = 0) {
  if (alturaDoObstaculo > 0) {
    const card = document.createElement('div')
    card.setAttribute('data-focus-obstruction', '')
    document.body.appendChild(card)
    vi.spyOn(card, 'getBoundingClientRect').mockReturnValue({
      top: window.innerHeight - alturaDoObstaculo, bottom: window.innerHeight,
      height: alturaDoObstaculo, left: 0, right: 0, width: 0, x: 0, y: 0, toJSON: () => ({})
    })
  }
  const Pagina = defineComponent({ setup: () => () => h('main', [h(MoreBelow)]) })
  const wrapper = await mountSuspended(Pagina, { attachTo: document.body })
  await nextTick()
  return wrapper
}

const dica = () => document.querySelector('[data-more-below]') as HTMLElement | null

/** O sentinela está em `topo`; a área observada termina em `tela - recuo`. */
function sentinelaEm (topo: number, recuo = 0) {
  const tela = window.innerHeight
  const limite = tela - recuo
  entregar?.([{
    isIntersecting: topo >= 0 && topo <= limite,
    boundingClientRect: { top: topo },
    rootBounds: { bottom: limite }
  }])
}

describe('MoreBelow — a dica de que ainda há conteúdo', () => {
  it('aparece enquanto o fim do conteúdo não apareceu e some quando ele aparece', async () => {
    const wrapper = await montar()
    expect(document.querySelector('[data-more-below-sentinel]')).not.toBeNull()

    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    expect(dica()).not.toBeNull()

    sentinelaEm(Math.round(window.innerHeight / 2))
    await nextTick()
    expect(dica()).toBeNull()
    wrapper.unmount()
  })

  // ⚠️ `isIntersecting` é falso DOS DOIS LADOS. Com ele, a dica sumia no fim do
  // conteúdo e VOLTAVA assim que a pessoa rolava para dentro do rodapé do site
  // — anunciando "tem mais abaixo" justamente no fim da página. Medido no login
  // em 375x667: sentinela em 752 (dica certa), 37 (some, certo), -11 (voltava).
  it('continua sumida depois que o fim do conteúdo passa por cima', async () => {
    const wrapper = await montar()

    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    expect(dica()).not.toBeNull()

    sentinelaEm(37)
    await nextTick()
    expect(dica()).toBeNull()

    sentinelaEm(-11)
    await nextTick()
    expect(dica()).toBeNull()
    wrapper.unmount()
  })

  // ⚠️ O DEGRADÊ ENCOSTA NO CARD. Enquanto a dica flutuava 12px acima do
  // obstáculo (o antigo `109px` para um card de 97), sobrava uma faixa de
  // conteúdo cru entre a lavagem e o card suspenso — visível e feia no checkout.
  // A folga não sumiu: virou recuo interno do chevron, então a pílula segue
  // exatamente onde estava e só o degradê desceu.
  it('apoia a base no topo do que ocupa a base da tela', async () => {
    const wrapper = await montar(97)
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    expect(dica()?.style.bottom).toBe('97px')
    wrapper.unmount()
  })

  // O sentinela é o destino do toque, e a margem de rolagem pela borda de baixo
  // é o que faz o fim parar ACIMA do card, em vez de atrás dele.
  it('o fim do conteúdo para acima do que flutua, não atrás', async () => {
    const wrapper = await montar(97)
    await nextTick()
    const sentinela = document.querySelector('[data-more-below-sentinel]') as HTMLElement
    expect(sentinela.style.scrollMarginBottom).toBe('97px')
    wrapper.unmount()
  })

  // O FIM SÓ CONTA ACIMA DO OBSTÁCULO: o sentinela pode estar dentro da tela e
  // atrás do card. Foi o que aconteceu no checkout — sentinela em 626 numa tela
  // de 667, com o card cobrindo de 490 a 587, e a dica sumia cedo demais.
  it('encolhe a área de observação pelo que flutua na base', async () => {
    const wrapper = await montar(97)
    await nextTick()
    expect(margemObservada).toBe('0px 0px -97px 0px')
    wrapper.unmount()
  })

  // ⚠️ SÓ O CHEVRON CAPTURA O TOQUE. A faixa teleportada cobre a largura inteira
  // da tela; se ela capturasse, engoliria o toque em tudo que estivesse atrás.
  // O degradê continua inerte e fora do leitor de tela — ele é desenho.
  it('o toque é do chevron, não da faixa', async () => {
    const wrapper = await montar()
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    expect(dica()?.className).toContain('pointer-events-none')
    expect(dica()?.getAttribute('aria-hidden')).toBeNull()
    const chevron = document.querySelector('[data-more-below-jump]') as HTMLElement
    expect(chevron.tagName).toBe('BUTTON')
    expect(chevron.className).toContain('pointer-events-auto')
    expect(chevron.getAttribute('aria-label')).toBe('Ir para o fim do conteúdo')
    wrapper.unmount()
  })

  // A seta é chrome e nunca senta sobre texto legível (OC-33 B1, 24/11): a lavagem
  // é sólida na faixa da pílula (folga de 12 + chevron de 48 = 60 de 80px, 75%) e
  // só dissolve acima dela. Com o degradê inteiro, "A partir das 15h" aparecia
  // atrás do chevron no checkout.
  it('a faixa da pílula é chão liso: o conteúdo some antes de chegar ao chevron', async () => {
    const wrapper = await montar()
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    const lavagem = document.querySelector('[data-more-below-wash]') as HTMLElement
    expect(lavagem.className).toContain('h-[80px]')
    expect(lavagem.className).toContain('from-background')
    expect(lavagem.className).toContain('from-75%')
    wrapper.unmount()
  })

  // O pedido é literal: clicar leva até o fim do conteúdo.
  it('clicar no chevron leva até o fim do conteúdo', async () => {
    const wrapper = await montar(97)
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    const sentinela = document.querySelector('[data-more-below-sentinel]') as HTMLElement
    const levar = vi.fn()
    sentinela.scrollIntoView = levar
    ;(document.querySelector('[data-more-below-jump]') as HTMLElement).click()
    expect(levar).toHaveBeenCalledWith({ block: 'end', behavior: 'smooth' })
    wrapper.unmount()
  })

  // Quem pediu menos movimento chega ao fim do mesmo jeito, sem o deslize.
  it('com menos movimento, o salto é de uma vez', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {}
    }))
    const wrapper = await montar()
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    const sentinela = document.querySelector('[data-more-below-sentinel]') as HTMLElement
    const levar = vi.fn()
    sentinela.scrollIntoView = levar
    ;(document.querySelector('[data-more-below-jump]') as HTMLElement).click()
    expect(levar).toHaveBeenCalledWith({ block: 'end', behavior: 'auto' })
    wrapper.unmount()
  })
  // #3608 (DEV-2026-263): a dica é moldura, não texto. Em rem ela dobrava com a fonte a
  // 200 % e, na folha da revisão, cobria a parte que rola inteira e o preço embaixo dela.
  it('a dica mede em px nos dois modos: não cresce com a fonte', async () => {
    const pagina = await montar()
    sentinelaEm(window.innerHeight + 85)
    await nextTick()
    const caixa = document.createElement('div')
    document.body.appendChild(caixa)
    const contida = await mountSuspended(MoreBelow, { props: { contained: true, container: caixa }, attachTo: caixa })
    await nextTick()
    sentinelaEm(window.innerHeight + 85)
    await nextTick()

    const dicas = [...document.querySelectorAll('[data-more-below]')] as HTMLElement[]
    expect(dicas).toHaveLength(2)
    for (const dica of dicas) {
      const chevron = dica.querySelector('[data-more-below-jump]') as HTMLElement
      const lavagem = dica.querySelector('[data-more-below-wash]') as HTMLElement
      const icone = chevron.querySelector('svg, span, i') as Element
      expect(chevron.className).toContain('size-[48px]')
      expect(lavagem.className).toContain('h-[80px]')
      expect(icone.getAttribute('class')).toContain('size-[24px]')
      const todas = [chevron, lavagem, icone].flatMap(el => (el.getAttribute('class') || '').split(/\s+/))
      expect(todas).not.toContain('size-12')
      expect(todas).not.toContain('size-6')
      expect(todas).not.toContain('h-20')
    }
    contida.unmount()
    pagina.unmount()
  })
})
