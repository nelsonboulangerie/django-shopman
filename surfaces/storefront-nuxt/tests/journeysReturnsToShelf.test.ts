import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'

// As jornadas que pegam as últimas unidades do Melonpan devolvem à vitrine o que puseram na
// sacola (#3294). A limpeza da J9 contava o botão "Remover" antes de a sacola chegar, achava
// zero e saía calada: no computador a reserva da cliente A ficava 30 min, e o X9 do
// substituto, logo depois, achava uma unidade só. Agora a limpeza decide pela leitura da
// sacola no servidor, tira o produto e confirma que saiu, e a falha dela aparece no relatório.

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
let customer: typeof import('./journeys/support/customer')

beforeAll(async () => {
  // O apoio das jornadas lê a pilha do ambiente ao ser importado.
  process.env.JOURNEY_STORE_URL ||= 'http://loja.jornadas.localhost:3190'
  process.env.JOURNEY_GESTOR_URL ||= 'http://gestor.jornadas.localhost:3194'
  process.env.JOURNEY_OTP_FILE ||= join(tmpdir(), 'jornadas-code')
  customer = await import('./journeys/support/customer')
})

describe('a devolução à vitrine no fim das jornadas (#3294)', () => {
  it('a devolução decide pela sacola que o servidor devolve ao abrir a página, e confirma que o produto saiu', () => {
    expect(typeof (customer as Record<string, unknown>).returnsToShelf).toBe('function')
    const source = read('./journeys/support/customer.ts')
    const body = source.slice(source.indexOf('export async function returnsToShelf'))
    const cartRead = body.indexOf("waitForResponse(r => r.url().includes('/api/v1/storefront/cart/')")
    const opened = body.indexOf("goto('/sacola')")
    expect(cartRead, 'a leitura da sacola é esperada a partir de antes de abrir a página').toBeGreaterThan(0)
    expect(opened).toBeGreaterThan(cartRead)
    expect(body.slice(opened)).toMatch(/cart\.items\.some\(/)
    expect(body.slice(body.indexOf('try {'), body.indexOf('} catch'))).toMatch(/click\(\)[\s\S]*toHaveCount\(0\)/)
    expect(body.slice(body.indexOf('} catch'))).toMatch(/expect\.soft\(/)
  })

  it.each([
    ['J9', './journeys/j9-um-toque-uma-reserva.spec.ts'],
    ['X9 do substituto', './journeys/x9-tipografia-decisiva.spec.ts']
  ])('a %s devolve o Melonpan pela devolução que espera a sacola, sem limpeza calada própria', (_, path) => {
    const spec = read(path)
    expect(spec).toMatch(/returnsToShelf\(/)
    expect(spec).not.toMatch(/Remover \$\{[A-Z_.a-z]+\}`, exact: true \}\)\.first\(\)\s*\n\s*if \(await trash\.count\(\)\)/)
  })
})
