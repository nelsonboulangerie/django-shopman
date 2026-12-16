import { describe, expect, it } from 'vitest'
import type { CatalogItemProjection, ReadyPromise } from '~/types/shopman'
import { productPageBadge, tileBadge } from '~/presentation/menu'
import { pickupStoreLines, productPromiseLine, promiseAddLabel } from '~/presentation/promise'

type Availability = CatalogItemProjection['availability']

// Um fato só por item (DEV-2026-1235). O servidor reconcilia o selo com a
// promessa (`presentation/promise.availability_with_promise`) e a trava em massa
// do servidor (`test_um_fato_por_item.py`) reprova a projection que dê dois
// estados. Aqui: para TODO par que o servidor pode mandar, o que o card, a ficha
// e o botão desenham diz uma coisa só. O fantasma viu "Lista de espera" no topo e
// "Disponível hoje na Nelson Boulangerie" abaixo do preço, em seis rodadas.

const NOW: ReadyPromise = { kind: 'ready', date: '2026-12-15', ready_at: '10:30', day_label: 'hoje', text: 'Disponível agora' }
const LATER: ReadyPromise = { kind: 'batch', date: '2026-12-15', ready_at: '17:00', day_label: 'hoje', text: 'Disponível a partir das 17h' }
const TOMORROW: ReadyPromise = { kind: 'batch', date: '2026-12-16', ready_at: '15:00', day_label: 'amanhã, quarta', text: 'Disponível amanhã, quarta, a partir das 15h' }
const CLOSED: ReadyPromise = { kind: 'preorder', date: '2026-12-16', ready_at: '09:00', day_label: 'amanhã, quarta', text: 'Disponível amanhã, quarta, a partir das 9h' }
const STORE = { name: 'Nelson Boulangerie', address: '' }

const LABELS: Record<Availability, string> = {
  available: 'Disponível',
  low_stock: 'Últimas unidades',
  planned_ok: 'Lista de espera',
  unavailable: 'Indisponível'
}
const AVAILABILITIES = Object.keys(LABELS) as Availability[]
const PROMISES: Array<ReadyPromise | null> = [null, NOW, LATER, TOMORROW, CLOSED]

// Os pares que o servidor recusa mandar (o mesmo `two_facts` da trava do servidor).
function serverSends (availability: Availability, promise: ReadyPromise | null): boolean {
  if (availability === 'unavailable') return promise === null
  if (availability === 'planned_ok') return promise === null || promise.day_label !== 'hoje'
  return true
}

const PAIRS = AVAILABILITIES.flatMap(availability =>
  PROMISES.filter(promise => serverSends(availability, promise)).map(promise => ({ availability, promise }))
)

describe('um fato só por item: todo par que o servidor manda', () => {
  it.each(PAIRS)('$availability com $promise.text', ({ availability, promise }) => {
    const projection = { availability, availability_label: LABELS[availability], promise }
    const pickup = pickupStoreLines(promise, STORE)
    const saysToday = pickup?.availableToday === true
    for (const badge of [tileBadge(projection), productPageBadge(projection)]) {
      if (!badge) continue
      // Fila nunca ao lado de "Disponível hoje".
      if (saysToday) expect(badge.label).not.toBe('Lista de espera')
      // O selo de outro dia nunca ao lado de "Disponível hoje"; o de hoje nunca ao lado de "Não disponível hoje".
      if (badge.label.startsWith('Disponível ') && !badge.label.startsWith('Disponível a partir')) expect(saysToday).toBe(false)
      if (badge.label.startsWith('Disponível a partir')) expect(saysToday).toBe(true)
    }
    // O botão e a linha da loja falam do mesmo dia.
    if (pickup) expect(promiseAddLabel(promise) === 'Adicionar').toBe(saysToday)
    // A frase da promessa na ficha nunca repete o "agora", que é o normal.
    if (promise?.kind === 'ready') expect(productPromiseLine(promise)).toBe('')
  })

  it('o par do fantasma (fila com a promessa de hoje) o servidor não manda', () => {
    expect(serverSends('planned_ok', NOW)).toBe(false)
    expect(serverSends('planned_ok', LATER)).toBe(false)
  })
})
