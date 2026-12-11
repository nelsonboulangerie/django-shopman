// SubstituteSheet (WP-S6): o aviso acionável do 409 sobe quando há cartIssue e
// adapta a copy — "esgotou" com alternativas vs "ajuste a quantidade" quando
// ainda há saldo. Dirigido pelo estado global cartIssue (useState).
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { nextTick } from 'vue'
import { mountSuspended, mockNuxtImport } from '@nuxt/test-utils/runtime'
import SubstituteSheet from '~/components/SubstituteSheet.vue'

mockNuxtImport('useSonner', () => {
  const fn: any = () => {}
  fn.success = () => {}
  fn.error = () => {}
  return fn
})

async function setIssue (issue: unknown) {
  const { useCartState } = await import('~/composables/useCartState')
  const store = useCartState()
  store.cartIssue.value = issue as never
}

const OUT_OF_STOCK = {
  title: 'Esgotou', detail: 'x', error_code: 'insufficient_supply',
  sku: 'CROISSANT', name: 'Croissant', requested_qty: 2, available_qty: 0,
  is_paused: false, is_planned: false, actions: [], items: [],
  substitutes: [{ sku: 'PAO', name: 'Pão', price_q: 400, price_display: 'R$ 4,00', image_url: null, available_qty: 5, can_order: true, target_qty: 2, reason: undefined }]
}

describe('SubstituteSheet', () => {
  beforeEach(async () => {
    document.cookie = 'csrftoken=testtoken'
    vi.unstubAllGlobals()
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue({ cart: { items: [], items_count: 0, is_empty: true } }))
    await setIssue(null)
  })

  it('stays closed when there is no cart issue', async () => {
    await mountSuspended(SubstituteSheet)
    expect(document.body.textContent).not.toContain('Não está disponível agora.')
  })

  it('surfaces the out-of-stock copy and the substitute when an issue is present', async () => {
    await setIssue(OUT_OF_STOCK)
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Não está disponível agora.')
    expect(body).toContain('Pão')
  })

  it('sem nada para levar, diz "não está disponível agora" uma vez só e a frase leva direto à lista (#2907)', async () => {
    await setIssue({ ...OUT_OF_STOCK, substitutes_intro: 'Que tal um destes no lugar de Croissant?' })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const sheet = document.querySelector('[data-substitute-sheet]')!
    const text = sheet.textContent || ''
    expect(text.match(/não está disponível agora/gi)).toHaveLength(1)
    expect(text).toContain('Que tal um destes no lugar de Croissant?')
    expect(text).not.toContain('Veja boas alternativas')
    expect(text).not.toContain('Ou troque por:')
    // A frase aparece uma vez: a lista não ganha rótulo próprio.
    expect(text.split('Que tal um destes').length - 1).toBe(1)
  })

  it('sem a frase do servidor, a folha monta a mesma com o nome do item', async () => {
    await setIssue({ ...OUT_OF_STOCK, substitutes_intro: '' })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    expect(document.querySelector('[data-substitute-sheet]')?.textContent).toContain('Que tal um destes no lugar de Croissant?')
  })

  it('com algo para levar, a troca segue como alternativa ao "Levar N"', async () => {
    await setIssue({ ...OUT_OF_STOCK, available_qty: 1, substitutes_intro: 'Que tal um destes no lugar de Croissant?' })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const text = document.querySelector('[data-substitute-sheet]')?.textContent || ''
    expect(text).toContain('Agora temos 1 unidade de Croissant.')
    expect(text).toContain('Levar 1 unidade')
    expect(text).toContain('Ou troque por:')
    expect(text).not.toContain('Que tal um destes')
  })

  it('offers "adjust quantity" copy when there is still available stock', async () => {
    await setIssue({ ...OUT_OF_STOCK, available_qty: 3, substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Ajuste a quantidade')
    expect(body).toContain('Levar 3 unidades')
  })

  it('adjust refusal shows the line ceiling as a total, not the free delta', async () => {
    // Fornada de 4, sacola com 2, pediu 6.
    await setIssue({ ...OUT_OF_STOCK, requested_qty: 6, available_qty: 4, line_qty: 2, is_planned: true, planned_offer_title: 'Disponível amanhã, quarta, a partir das 7h', planned_offer_message: '', substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Reservar 4 no total')
    expect(body).not.toContain('Reservar 2')
  })

  it('o próximo lote diz quando fica disponível e oferece Reservar, sem outra frase (dono, 24/11/2026)', async () => {
    await setIssue({ ...OUT_OF_STOCK, requested_qty: 6, available_qty: 4, is_planned: true, planned_offer_title: 'Disponível a partir das 15h', planned_offer_message: '', substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Disponível a partir das 15h')
    // O lote cobre MENOS do que ela pediu (6): o número é a verdade que ela precisa ver.
    expect(body).toContain('Reservar 4')
    expect(body).not.toContain('unidades')
    expect(body).not.toContain('Agora temos')
    expect(body).not.toMatch(/pront/i)
  })

  it('quando o lote cobre o que ela pediu, o botão é só "Reservar" (dono, 24/11/2026)', async () => {
    await setIssue({ ...OUT_OF_STOCK, requested_qty: 3, available_qty: 4, is_planned: true, planned_offer_title: 'Disponível a partir das 15h', planned_offer_message: '', substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const labels = [...document.body.querySelectorAll('button')].map(button => (button.textContent || '').trim())
    expect(labels).toContain('Reservar')
    expect(labels.some(label => /^Reservar \d/.test(label))).toBe(false)
  })

  it('a line already at its ceiling is told so, with no button that shrinks it', async () => {
    // Linha com 4, pediu 5.
    await setIssue({ ...OUT_OF_STOCK, requested_qty: 5, available_qty: 4, line_qty: 4, isNotifiable: true, substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Não dá para levar mais')
    expect(body).toContain('Todas as unidades de Croissant que temos agora já estão na sua sacola.')
    expect(body).not.toMatch(/Levar \d/)
    expect(body).not.toContain('Ajuste a quantidade')
  })

  it('an item of another date is another order, in the store voice', async () => {
    const detail = 'Croissant é para amanhã, e sua sacola é para hoje. Cada pedido tem uma data só: envie este e monte outro pedido para amanhã.'
    await setIssue({ ...OUT_OF_STOCK, error_code: 'cart_date_mismatch', title: 'Isso fica para outro pedido', detail, requested_qty: 1, available_qty: null, line_qty: null, substitutes: [] })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Isso fica para outro pedido')
    expect(body).toContain('outro pedido para amanhã')
    expect(body).toContain('Ver minha sacola')
    expect(body).not.toContain('Ajuste a quantidade')
    expect(body).not.toContain('Ficou indisponível')
    expect(body).not.toContain('Ver o cardápio de hoje')
  })
})

// Encomenda acima do plano da data (#3686): a recusa diz a data e oferece a próxima.
// O "Trocar" (PUT cart/day/) guarda o corpo, para conferir o dia que foi.
// Import dinâmico: os imports não mudam e o corpo da recusa é variável.
const dayCalls: Array<Record<string, unknown>> = []
let dayRefusal: Record<string, unknown> | null = null
const { registerEndpoint } = await import('@nuxt/test-utils/runtime')
const { readBody, setResponseStatus } = await import('h3')
registerEndpoint('/api/v1/cart/day/', {
  method: 'PUT',
  handler: async (event) => {
    dayCalls.push(await readBody(event))
    if (dayRefusal) {
      setResponseStatus(event, 409)
      return dayRefusal
    }
    return { cart: { items: [], items_count: 0, is_empty: true } }
  }
})

describe('SubstituteSheet: a próxima data que serve', () => {
  const OVER_PLAN = {
    ...OUT_OF_STOCK, requested_qty: 60, available_qty: 42, is_planned: true, substitutes: [],
    cart_date_display: 'quinta, 11/12', next_date: '2026-12-13', next_date_display: 'sábado, 13/12'
  }

  beforeEach(async () => {
    document.cookie = 'csrftoken=testtoken'
    vi.unstubAllGlobals()
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue({ cart: { items: [], items_count: 0, is_empty: true } }))
    await setIssue(null)
  })

  it('diz a data da sacola e oferece a próxima, sem o beco do cardápio de hoje', async () => {
    await setIssue({ ...OVER_PLAN, available_qty: 0, is_planned: false })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    const body = document.body.textContent || ''
    expect(body).toContain('Para quinta, 11/12, não temos 60 unidades.')
    expect(document.querySelector('[data-next-day]')?.textContent?.trim()).toBe('Pedir 60 unidades para sábado, 13/12')
    expect(body).toContain('O pedido todo passa para esse dia.')
    expect(body).not.toContain('Ver o cardápio de hoje')
  })

  it('o toque passa a sacola inteira para a próxima data e a folha fecha', async () => {
    await setIssue(OVER_PLAN)
    await mountSuspended(SubstituteSheet)
    await nextTick()
    // A folha montada por último é a deste caso.
    ;([...document.querySelectorAll('[data-next-day]')].at(-1) as HTMLElement).click()
    await vi.waitFor(async () => {
      const { useCartState } = await import('~/composables/useCartState')
      expect(useCartState().cartIssue.value).toBeNull()
    })
    expect(dayCalls).toEqual([{ date: '2026-12-13', without: [] }])
  })

  it('a recusa do envio, como o servidor a manda, chega à folha com as datas', async () => {
    const { useCartState } = await import('~/composables/useCartState')
    useCartState().raiseStockIssue({
      ...OVER_PLAN, cart_date: '2026-12-11', available_qty: 0, is_planned: false,
      cart_date_display: 'quinta, 11/12', next_date: '2026-12-13', next_date_display: 'sábado, 13/12'
    })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    expect(document.body.textContent).toContain('Para quinta, 11/12, não temos 60 unidades.')
    expect([...document.querySelectorAll('[data-next-day]')].at(-1)?.textContent?.trim()).toBe('Pedir 60 unidades para sábado, 13/12')
  })

  it('a troca recusada numa corrida deixa a folha aberta, com as outras saídas', async () => {
    dayRefusal = { error_code: 'cart_day_change_refused', title: 'Brioche não está disponível para sábado, 13/12', items: [] }
    dayCalls.length = 0
    const { useSonner } = await import('#imports')
    const toastError = vi.spyOn(useSonner as unknown as { error: (message: string) => void }, 'error')
    try {
      await setIssue(OVER_PLAN)
      await mountSuspended(SubstituteSheet)
      await nextTick()
      ;([...document.querySelectorAll('[data-next-day]')].at(-1) as HTMLElement).click()
      await vi.waitFor(() => expect(dayCalls).toHaveLength(1))
      // A recusa diz por quê: a frase do servidor vai no aviso.
      await vi.waitFor(() => expect(toastError).toHaveBeenCalledWith('Brioche não está disponível para sábado, 13/12'))
      const { useCartState } = await import('~/composables/useCartState')
      expect(useCartState().cartIssue.value?.next_date).toBe('2026-12-13')
    } finally {
      dayRefusal = null
      toastError.mockRestore()
    }
  })

  it('a troca recusada sem title mostra o detail do servidor', async () => {
    dayRefusal = { error_code: 'cart_day_change_refused', detail: 'O sábado acabou de lotar', items: [] }
    dayCalls.length = 0
    const { useSonner } = await import('#imports')
    const toastError = vi.spyOn(useSonner as unknown as { error: (message: string) => void }, 'error')
    try {
      await setIssue(OVER_PLAN)
      await mountSuspended(SubstituteSheet)
      await nextTick()
      ;([...document.querySelectorAll('[data-next-day]')].at(-1) as HTMLElement).click()
      await vi.waitFor(() => expect(dayCalls).toHaveLength(1))
      await vi.waitFor(() => expect(toastError).toHaveBeenCalledWith('O sábado acabou de lotar'))
      const { useCartState } = await import('~/composables/useCartState')
      expect(useCartState().cartIssue.value?.next_date).toBe('2026-12-13')
    } finally {
      dayRefusal = null
      toastError.mockRestore()
    }
  })

  it('a troca aceita confirma a data no aviso', async () => {
    dayCalls.length = 0
    const { useSonner } = await import('#imports')
    const toastSuccess = vi.spyOn(useSonner as unknown as { success: (message: string) => void }, 'success')
    try {
      await setIssue(OVER_PLAN)
      await mountSuspended(SubstituteSheet)
      await nextTick()
      ;([...document.querySelectorAll('[data-next-day]')].at(-1) as HTMLElement).click()
      await vi.waitFor(() => expect(toastSuccess).toHaveBeenCalledWith('Pedido passado para sábado, 13/12.'))
      const { useCartState } = await import('~/composables/useCartState')
      expect(useCartState().cartIssue.value).toBeNull()
    } finally {
      toastSuccess.mockRestore()
    }
  })

  it('sem próxima data, a folha é a de sempre', async () => {
    await setIssue({ ...OVER_PLAN, next_date: '', next_date_display: '', cart_date_display: '' })
    await mountSuspended(SubstituteSheet)
    await nextTick()
    expect(document.querySelector('[data-next-day]')).toBeNull()
  })
})
