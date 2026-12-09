// Tem mais abaixo — a regra pura da dica de rolagem.
//
// Irmã do próximo foco, e a outra metade do mesmo contrato com a área visível:
// um responde "onde eu devo estar agora", esta responde "ainda há coisa que
// você não viu". As duas convivem, e devem: com a ação fixa num card e sem a
// dica, dá para avançar sem nunca ver as opções que ficaram abaixo.
//
// Esta camada não toca o DOM — só decide. A observação e o desenho vivem em
// `composables/useMoreBelow` e `components/MoreBelow.vue`.
// Espelhado em `storefront-nuxt/app/presentation/moreBelow.ts`.

// Folga entre o CHEVRON e o que flutua na base (card de ação, barra).
//
// ⚠️ A folga é do chevron, NÃO do degradê. Enquanto ela morou aqui, no
// posicionamento da dica inteira, o degradê parava 12px acima do card e sobrava
// uma faixa de conteúdo cru entre os dois — a lavagem prometia dissolver e
// largava o texto legível justo na borda. O degradê encosta no obstáculo; o
// chevron recua por dentro. Por isso `hintOffset` não soma mais nada: quem
// aplica a folga é o recuo interno do desenho.
export const HINT_GAP = 12;

// Onde a base da dica se apoia: exatamente no topo do que flutua embaixo.
export function hintOffset(obstructedBottom: number): number {
  return Math.max(0, obstructedBottom);
}

// Quem pediu menos movimento recebe a dica PARADA, não a ausência dela: a
// informação é a mesma, só o movimento sai. É por isso que ela precisa ser
// grande o bastante para ser vista sem animar.
export function hintMotionClass(reducedMotion: boolean): string {
  return reducedMotion ? "" : "animate-bounce [animation-duration:1.6s]";
}

// Quem pediu menos movimento também não quer a página deslizando sob o olho:
// o toque na dica leva ao fim do mesmo jeito, só que de uma vez.
export function hintScrollBehavior(reducedMotion: boolean): ScrollBehavior {
  return reducedMotion ? "auto" : "smooth";
}

// A PÍLULA (o chevron que leva ao fim) e A LAVAGEM (o degradê), em px como a loja
// (#3582, #3608): a régua não cresce com a fonte do navegador.
//
// ⚠️ A SETA SENTA SOBRE CHÃO LISO. A lavagem é sólida embaixo e só dissolve acima da
// pílula: a faixa sólida é `HINT_GAP + HINT_PILL` (60) de `HINT_WASH` (80), os 75% do
// `from-75%`. Com o degradê inteiro (#856), do meio do chevron para cima o texto atrás
// já aparecia quase inteiro e seguia legível (#3589).
export const HINT_PILL = 48;
export const HINT_WASH = 80;

// A ALTURA DA DICA (a lavagem, `HINT_WASH`). É também o quanto de conteúdo ela cobre.
//
// ⚠️ RESTO MENOR QUE A DICA NÃO GANHA DICA. Na Central a 390 px (onda da
// Central, 09/10/2026) a lista passava da dobra por 45 px: a dica aparecia, e a
// seta caía em cima do texto do rodapé ("Avisos neste dispositivo: …"), que era
// justamente o resto. Uma dica que cobre mais do que esconde não avisa, atrapalha.
// O fim conta como alcançado quando o que falta cabe sob a própria dica.
export const HINT_REACH = HINT_WASH;

// O fim do conteúdo já apareceu: o topo do sentinela está na linha de baixo da
// área visível (descontado o que flutua na base) ou até `HINT_REACH` abaixo dela.
export function endReached(sentinelTop: number, visibleBottom: number, reach = HINT_REACH): boolean {
  return sentinelTop <= visibleBottom + reach;
}

// DENTRO DE UMA COLUNA QUE ROLA (a comanda do PDV), a lista é de LINHAS: uma linha
// cortada ao meio sob o bloco de ação, sem dica, parece o fim da comanda (auditoria
// da coordenação, 10/10/2026). Ali qualquer resto ganha dica: o degradê dissolve a
// linha cortada, que é a própria mensagem.
export const CONTAINED_HINT_REACH = 0;

// A dica existe enquanto o FIM do conteúdo não apareceu. Nada de calcular
// posição de rolagem: quem responde é um sentinela no fim, observado.
export function shouldHint(endReached: boolean, enabled = true): boolean {
  return enabled && !endReached;
}
