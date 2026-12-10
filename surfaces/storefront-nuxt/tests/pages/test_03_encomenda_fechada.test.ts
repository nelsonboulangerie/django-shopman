// Aceite pendente (#3575): a jornada 03, com a casa fechada, usa o "+" do cardápio,
// confirma o dia quando a versão B abre a folha "Quando" e chega ao acompanhamento; o
// caminho aberto continua chamando `addsFromMenu`. O teste roda a própria spec da jornada
// com um `Page` falso e os passos de apoio mockados: sem pilha, sem servidor e sem browser.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const estado = vi.hoisted(() => ({
  teste: null as null | { nome: string, fn: (fixtures: { page: any }, info: any) => Promise<void> },
  apoio: [] as string[],
}))

vi.mock('@playwright/test', () => {
  const test: any = (nome: string, fn: any) => { estado.teste = { nome, fn } }
  test.step = async (_nome: string, fn: any) => await fn()
  const expect: any = () => ({
    toBeVisible: async () => {},
    toBeChecked: async () => {},
    toContainText: async () => {},
    toHaveCount: async () => {},
    toHaveURL: async () => {},
  })
  return { expect, test }
})

vi.mock('../e2e/journeys/support/audit', () => ({ auditStep: async () => {} }))
vi.mock('../e2e/journeys/support/steps', () => ({
  opens: async () => { estado.apoio.push('opens') },
  addsFromMenu: async () => { estado.apoio.push('addsFromMenu') },
  goesToCheckout: async () => { estado.apoio.push('goesToCheckout') },
  reviewsAndSends: async () => { estado.apoio.push('reviewsAndSends'); return 'PED-1' },
}))
vi.mock('../e2e/journeys/support/experience', () => ({ hydrated: async () => {} }))

type Chamada = string

function locator (chamadas: Chamada[], rotulo: string, opcoes: { visivel?: boolean, marcado?: boolean, contar?: number } = {}) {
  const eu: any = {
    first: () => eu,
    isVisible: async () => opcoes.visivel ?? true,
    isChecked: async () => opcoes.marcado ?? true,
    count: async () => opcoes.contar ?? 1,
    click: async () => { chamadas.push(`${rotulo}:click`) },
    getByText: (texto: string) => locator(chamadas, `${rotulo} texto ${texto}`),
    getByRole: (papel: string, o: any) => locator(chamadas, `${rotulo} ${papel} ${String(o?.name)}`),
  }
  return eu
}

function pagina (chamadas: Chamada[], cena: { folha: boolean, dias: number }) {
  return {
    goto: async (url: string) => { chamadas.push(`goto ${url}`) },
    waitForLoadState: async () => {},
    waitForFunction: async () => {},
    locator: (seletor: string) => locator(chamadas, `locator ${seletor}`, { visivel: seletor === '[data-menu-day-sheet]' ? cena.folha : true }),
    getByRole: (papel: string, o: any) => {
      const nome = String(o?.name)
      if (papel === 'button' && nome === 'Simular pagamento') chamadas.push('acompanhamento')
      if (papel === 'radio' && nome.startsWith('/^(Amanhã')) {
        chamadas.push('busca radio dia')
        return locator(chamadas, 'radio dia', { contar: cena.dias })
      }
      return locator(chamadas, `${papel} ${nome}`)
    },
  }
}

async function rodar (cena: { folha: boolean, dias: number }, fechada = true) {
  vi.resetModules()
  estado.teste = null
  estado.apoio = []
  if (fechada) process.env.JOURNEY_STORE_CLOSED = '1'
  else delete process.env.JOURNEY_STORE_CLOSED
  await import('../e2e/journeys/03-encomenda-outro-dia.spec')
  expect(estado.teste, 'a spec da jornada registrou o teste').not.toBeNull()
  const chamadas: Chamada[] = []
  const info = { annotations: [] as Array<{ type: string, description: string }> }
  await estado.teste!.fn({ page: pagina(chamadas, cena) }, info)
  return { chamadas, apoio: estado.apoio }
}

beforeEach(() => { process.env.JOURNEY_STORE_CLOSED = '1' })
afterEach(() => { delete process.env.JOURNEY_STORE_CLOSED })

describe('a encomenda com a loja fechada na jornada 03 (#3575)', () => {
  it('aberta: o caminho de hoje continua chamando addsFromMenu e não passa pelo cardápio', async () => {
    const { chamadas, apoio } = await rodar({ folha: false, dias: 1 }, false)
    expect(apoio).toContain('addsFromMenu')
    expect(chamadas).not.toContain('goto /menu')
    expect(chamadas).toContain('radio /^A partir das \\d{1,2}h(\\d{2})?$/:click')
  })

  it('B: o "+" abre "Quando", confirma amanhã e a jornada chega ao acompanhamento', async () => {
    const { chamadas, apoio } = await rodar({ folha: true, dias: 0 })
    expect(chamadas).toContain('goto /menu')
    expect(chamadas).toContain('button Adicionar Tabatière:click')
    expect(chamadas).toContain('locator [data-menu-day-sheet] button /^Encomendar para/:click')
    expect(apoio).not.toContain('addsFromMenu')
    expect(chamadas).toContain('link /^Sacola, \\d+ ite(m|ns)$/:click')
    expect(chamadas).toContain('radio /^Retirada/:click')
    expect(chamadas).toContain('radio /^A partir das \\d{1,2}h(\\d{2})?$/:click')
    expect(chamadas).toContain('radio /^Pix/:click')
    expect(apoio).toContain('reviewsAndSends')
    expect(chamadas).toContain('acompanhamento')
  })

  it('A: o "+" põe direto, a jornada consulta o dia e chega ao acompanhamento', async () => {
    const { chamadas, apoio } = await rodar({ folha: false, dias: 1 })
    expect(chamadas).toContain('goto /menu')
    expect(apoio).not.toContain('addsFromMenu')
    expect(chamadas).not.toContain('locator [data-menu-day-sheet] button /^Encomendar para/:click')
    expect(chamadas).toContain('busca radio dia')
    expect(chamadas).toContain('radio /^A partir das \\d{1,2}h(\\d{2})?$/:click')
    expect(chamadas).toContain('radio /^Pix/:click')
    expect(apoio).toContain('reviewsAndSends')
    expect(chamadas).toContain('acompanhamento')
  })
})
