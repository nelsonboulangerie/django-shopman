// Ao cliente, item que não se vende agora diz SEMPRE "não está disponível agora", sem
// o motivo (dono, 02/12/2026: "Já tinha solicitado isso, mas se perdeu..."). Esgotado,
// pausado pela casa, fora do canal e fora da fornada são assunto do operador. A exceção
// que fica é a promessa com hora ("Disponível a partir das 15h"), que não é motivo.
// "Não temos" é só para o que não existe no cardápio, nunca para o item da casa.
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const APP = join(__dirname, '..', 'app')

function sourceFiles (dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sourceFiles(path)
    return /\.(vue|ts)$/.test(name) ? [path] : []
  })
}

// Tira o que está entre `open` e `close` por posição, não por regex: a trava lê o fonte,
// não sanitiza HTML, e cortar por índice não deixa sobra de marcador pela metade.
function cutBetween (source: string, open: string, close: string): string {
  let out = ''
  let from = 0
  for (;;) {
    const start = source.indexOf(open, from)
    if (start === -1) return out + source.slice(from)
    out += source.slice(from, start)
    const end = source.indexOf(close, start + open.length)
    if (end === -1) return out
    from = end + close.length
  }
}

function withoutComments (source: string): string {
  return cutBetween(cutBetween(source, '<!--', '-->'), '/*', '*/')
    .split('\n')
    .map(line => line.replace(/(^|[^:'"`])\/\/.*$/, '$1'))
    .join('\n')
}

// Cada motivo que a cliente nunca lê. O selo seco "Indisponível" também sai: a frase
// é uma só, em toda superfície (Concierge, loja, iFood).
const FORBIDDEN: Array<[RegExp, string]> = [
  [/esgotad[oa]s?\b/i, 'esgotado'],
  [/acab(ou|aram) agora/i, 'acabou agora'],
  [/fora de venda/i, 'fora de venda'],
  [/não está à venda/i, 'não está à venda'],
  [/não temos substitut/i, 'não temos substituto'],
  [/(>|['"`])Indisponível(<|['"`])/, 'selo "Indisponível"'],
  [/itens? indisponíve(l|is) (está |estão )?escondid/i, 'indisponível escondido'],
]

// O que fica, e por quê: a faixa de horário cheia não é item da casa.
const ALLOWED = [
  "slot.reason || 'Esgotado para este horário.'",
]

describe('indisponível ao cliente: sempre "não está disponível agora", sem motivo', () => {
  it('nenhum texto da loja diz o motivo da indisponibilidade', () => {
    const offenders = sourceFiles(APP).flatMap((path) => {
      const lines = withoutComments(readFileSync(path, 'utf8')).split('\n')
      return lines
        .map((line, index) => ({ line: line.trim(), number: index + 1 }))
        .filter(({ line }) => !ALLOWED.some(allowed => line.includes(allowed)))
        .flatMap(({ line, number }) => FORBIDDEN
          .filter(([pattern]) => pattern.test(line))
          .map(([, label]) => `${relative(APP, path)}:${number}: ${label}: ${line}`))
    })
    expect(offenders).toEqual([])
  })

  it('o selo dos cards, da PDP e da escolha diz a frase do dono', () => {
    for (const file of ['components/ProductTile.vue', 'components/ProductListItem.vue', 'components/ProductChoiceGroupItem.vue', 'pages/produto/[sku].vue']) {
      expect(readFileSync(join(APP, file), 'utf8'), file).toContain('>Não disponível agora</UiBadge>')
    }
  })

  it('na foto pequena do cardápio o selo cabe em duas linhas ("Não disponível" / "agora")', () => {
    // A foto tem 112 px; "Não disponível" mede 94 px a 14 px. Com o respiro padrão do
    // selo (10 px de cada lado) quebrava em três linhas; `px-1` deixa em duas.
    for (const file of ['components/ProductListItem.vue', 'components/ProductChoiceGroupItem.vue']) {
      expect(readFileSync(join(APP, file), 'utf8'), file).toMatch(/<UiBadge class="[^"]*\bpx-1\b[^"]*"[^>]*>Não disponível agora<\/UiBadge>/)
    }
  })
})
