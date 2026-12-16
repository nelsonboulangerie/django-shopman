import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'
import { promiseAddLabel } from '../app/presentation/promise'
import type { ReadyPromise } from '../app/types/shopman'

// A J5 toca no botão do produto que a loja escreve: "Adicionar" ou "Encomendar para <dia>"
// (#3294). A expressão da jornada não aceitava "amanhã" (o "ã" ficava fora): só passava no
// sábado, quando a próxima abertura é "segunda". A expressão tem de casar todo rótulo que a
// loja escreve, e só ele.

let customer: typeof import('./journeys/support/customer')

beforeAll(async () => {
  // O apoio das jornadas lê a pilha do ambiente ao ser importado.
  process.env.JOURNEY_STORE_URL ||= 'http://loja.jornadas.localhost:3190'
  process.env.JOURNEY_GESTOR_URL ||= 'http://gestor.jornadas.localhost:3194'
  process.env.JOURNEY_OTP_FILE ||= join(tmpdir(), 'jornadas-code')
  customer = await import('./journeys/support/customer')
})

const promise = (dayLabel: string): ReadyPromise => ({ kind: 'preorder', date: '2026-12-16', ready_at: '09:00', day_label: dayLabel, text: '' })
const DAY_LABELS = ['hoje', 'amanhã, quarta', 'segunda, 21/12', 'terça, 22/12', 'quarta, 23/12', 'quinta, 24/12', 'sexta, 25/12', 'sábado, 26/12', 'domingo, 27/12']

describe('o botão do produto que a J5 toca (#3294)', () => {
  it('casa todo rótulo que a loja escreve no botão do produto', () => {
    const label = (customer as Record<string, unknown>).addOrPreorderLabel
    expect(label).toBeInstanceOf(RegExp)
    for (const day of DAY_LABELS) {
      const text = promiseAddLabel(promise(day))
      expect((label as RegExp).test(text), `"${text}"`).toBe(true)
    }
    expect((label as RegExp).test(promiseAddLabel(null))).toBe(true)
  })

  it('não casa os botões de "Você também pode gostar", que levam o nome do outro produto', () => {
    const label = (customer as Record<string, unknown>).addOrPreorderLabel
    expect(label).toBeInstanceOf(RegExp)
    expect((label as RegExp).test('Adicionar Croissant')).toBe(false)
    expect((label as RegExp).test('Encomendar para amanhã Pão de queijo')).toBe(false)
  })
})
