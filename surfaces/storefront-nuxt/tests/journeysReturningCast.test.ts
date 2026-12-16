import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'

// Quem volta, nas jornadas, é de uma jornada só em cada projeto (#3294). O código por SMS
// tem espera de reenvio por telefone, e as jornadas de um projeto rodam em fila: a J11 no
// computador entrava com a Ana segundos depois de a J10 entrar com ela, e caía em "Você
// pode pedir outro em 47 segundos".

type Support = typeof import('./journeys/support/stack')
let support: Support
const PROJECTS = ['cliente-375', 'cliente-1366']

beforeAll(async () => {
  // O apoio das jornadas lê a pilha do ambiente ao ser importado.
  process.env.JOURNEY_STORE_URL ||= 'http://loja.jornadas.localhost:3190'
  process.env.JOURNEY_GESTOR_URL ||= 'http://gestor.jornadas.localhost:3194'
  process.env.JOURNEY_OTP_FILE ||= join(tmpdir(), 'jornadas-code')
  support = await import('./journeys/support/stack')
})

describe('o elenco de quem volta nas jornadas (#3294)', () => {
  it('no mesmo projeto, cada telefone é de uma jornada só', () => {
    expect(Array.isArray(support.returningCast)).toBe(true)
    for (const project of PROJECTS) {
      const journeysByPhone = new Map<string, Set<string>>()
      for (const role of support.returningCast.filter(r => (r.projects as readonly string[]).includes(project))) {
        journeysByPhone.set(role.customer.phone, (journeysByPhone.get(role.customer.phone) ?? new Set()).add(role.journey))
      }
      const shared = [...journeysByPhone].filter(([, journeys]) => journeys.size > 1)
      expect(shared, `em ${project}, o mesmo telefone em mais de uma jornada`).toEqual([])
    }
  })

  it('a J10 e a J11, uma logo depois da outra, entram com clientes diferentes nos dois projetos', () => {
    expect(typeof support.returningCustomer).toBe('function')
    for (const project of PROJECTS) {
      const testInfo = { project: { name: project } } as Parameters<Support['returningCustomer']>[1]
      expect(support.returningCustomer('J11', testInfo).phone).not.toBe(support.returningCustomer('J10', testInfo).phone)
      expect(support.returningCustomer('J11', testInfo).home).toBeTruthy()
    }
  })

  it('jornada sem cliente no projeto diz qual falta', () => {
    expect(typeof support.returningCustomer).toBe('function')
    const desktop = { project: { name: 'cliente-1366' } } as Parameters<Support['returningCustomer']>[1]
    expect(() => support.returningCustomer('X10', desktop)).toThrow('a X10 não tem cliente que volta no projeto cliente-1366')
  })
})
