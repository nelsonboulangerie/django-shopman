import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// A J14 no computador toca em "Liberar o Chrome" no celular e espera a frase que a página
// diz a quem liberou de OUTRO navegador (#3294). A jornada esperava "Pronto, pode voltar à
// loja", que a /liberar-acesso nunca disse: o título dela, nesse caso, é "Pronto, pode
// voltar ao computador". A jornada mede a página que existe, não uma frase antiga.

const spec = readFileSync(new URL('./journeys/j14-entrar-pelo-whatsapp.spec.ts', import.meta.url), 'utf8')
const page = readFileSync(new URL('../app/pages/liberar-acesso.vue', import.meta.url), 'utf8')

function releaseHeadingsExpected (): string[] {
  const body = spec.slice(spec.indexOf('async function releasesFromPhone'))
  const end = body.indexOf('\n}\n')
  const fn = end > 0 ? body.slice(0, end) : body
  return [...fn.matchAll(/getByRole\('heading', \{ name: '([^']+)', level: 1 \}\)/g)].map(m => m[1]!)
}

function headingOfState (state: string): string {
  const block = page.match(new RegExp(`state === '${state}'">\\s*<h1[^>]*>\\s*([^<]+?)\\s*</h1>`))
  expect(block, `a página tem o título do estado ${state}`).not.toBeNull()
  return block![1]!
}

describe('a J14 espera o título que a /liberar-acesso diz (#3294)', () => {
  it('depois do toque em "Liberar" no celular, o título é o de quem volta ao computador', () => {
    const expected = releaseHeadingsExpected()
    expect(expected).toHaveLength(1)
    expect(expected[0]).toBe(headingOfState('computer'))
  })
})
