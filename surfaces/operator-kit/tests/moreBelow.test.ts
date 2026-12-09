import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { HINT_GAP, HINT_REACH, HINT_WASH, endReached, hintMotionClass, hintOffset, hintScrollBehavior, shouldHint } from "../app/presentation/moreBelow";

// Regra pura da dica "tem mais abaixo" (sem DOM). O comportamento de observar
// o fim do conteúdo vive no composable e é testado em tests/composables.
describe('tem mais abaixo — regra pura', () => {
  // ⚠️ A BASE DA DICA ENCOSTA NO OBSTÁCULO. Enquanto `hintOffset` somava a
  // folga, o degradê parava 12px acima do card suspenso e sobrava uma faixa de
  // conteúdo cru entre os dois — feio e visível no checkout da loja. A folga não
  // sumiu: virou recuo interno do chevron (`HINT_GAP` no `padding-bottom` do
  // desenho), então a pílula segue exatamente onde estava.
  it('a base da dica se apoia no topo do que ocupa a base, sem folga', () => {
    expect(hintOffset(0)).toBe(0)
    expect(hintOffset(97)).toBe(97)
  })

  it('a folga continua existindo, e é do chevron', () => {
    expect(HINT_GAP).toBe(12)
  })

  it('obstáculo negativo não puxa a dica para fora da tela', () => {
    expect(hintOffset(-40)).toBe(0)
  })

  // Quem pediu menos movimento recebe o salto de uma vez, não o deslize.
  it('menos movimento leva ao fim sem deslizar', () => {
    expect(hintScrollBehavior(false)).toBe('smooth')
    expect(hintScrollBehavior(true)).toBe('auto')
  })

  // Quem pediu menos movimento recebe a dica PARADA, não a ausência dela.
  it('menos movimento tira a animação, não a dica', () => {
    expect(hintMotionClass(false)).toContain('animate-bounce')
    expect(hintMotionClass(true)).toBe('')
  })

  // Central a 390: a lista passava da dobra por 45 px e a seta cobria o texto do
  // rodapé, que era o próprio resto. Resto que cabe sob a dica não ganha dica.
  it('resto menor que a dica não ganha dica: a seta não cobre o fim', () => {
    expect(HINT_REACH).toBe(HINT_WASH)
    expect(HINT_REACH).toBe(80)
    // linha de baixo da área visível em 779; o sentinela 45 px abaixo.
    expect(endReached(824, 779)).toBe(true)
    expect(endReached(779 + HINT_REACH, 779)).toBe(true)
    expect(endReached(779 + HINT_REACH + 1, 779)).toBe(false)
    expect(endReached(300, 779)).toBe(true)
  })

  it('a dica existe enquanto o fim do conteúdo não apareceu', () => {
    expect(shouldHint(false)).toBe(true)
    expect(shouldHint(true)).toBe(false)
    expect(shouldHint(false, false)).toBe(false)
  })
})

// A dica (z-30) passava por cima do painel de filtros aberto no celular: os overlays
// do Nuxt UI não têm z-index e valem pela ordem no DOM. Com um diálogo aberto ela
// some, por CSS (o par `role=dialog` + `data-state=open` do Reka).
describe('tem mais abaixo — nunca por cima de overlay', () => {
  it('some enquanto houver diálogo aberto', () => {
    const source = readFileSync(new URL('../app/components/MoreBelow.vue', import.meta.url), 'utf8')
    expect(source).toContain('[body:has([role=dialog][data-state=open])_&]:hidden')
  })
})

describe("Tem mais abaixo contida (coluna que rola)", () => {
  it("qualquer resto ganha dica: a linha cortada sob o bloco de ação não parece o fim", async () => {
    const { endReached, CONTAINED_HINT_REACH, HINT_REACH } = await import("../app/presentation/moreBelow");
    expect(CONTAINED_HINT_REACH).toBe(0);
    // Fim 30 px abaixo da borda do contêiner: na janela não ganha dica, na coluna ganha.
    expect(endReached(530, 500, HINT_REACH)).toBe(true);
    expect(endReached(530, 500, CONTAINED_HINT_REACH)).toBe(false);
    expect(endReached(500, 500, CONTAINED_HINT_REACH)).toBe(true);
  });
});
