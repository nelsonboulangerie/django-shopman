// O anel de foco que a tela desenha, lido do estilo computado do elemento em foco.
//
// O anel da casa é uma sombra sólida (`ring-[3px]` do kit: deslocamento 0, desfoque 0,
// espalhamento de 3 px) ou um contorno. Ele entra por transição de `box-shadow`, e no
// meio dela o Chromium escreve o espalhamento como ele está: `0.0983932px`, e, no
// primeiro quadro, `6.98976e-05px` (abaixo de 0,0001 o número sai em notação
// científica). A J12 lia o primeiro dígito e via anel no `6` de `6.98976e-05px`:
// o `expect.poll` passava no primeiro quadro da transição e a medida, 13 ms depois,
// dizia que não havia anel (#5548). Aqui se lê o número.

/** O que a página devolve do elemento em foco para a medida do anel. */
export interface FocusRingStyle {
  boxShadow: string;
  outlineStyle: string;
  outlineWidth: string;
}

/** O espalhamento, em px, da sombra sólida mais larga (deslocamento e desfoque 0). */
export function solidRingPx(boxShadow: string): number {
  if (!boxShadow || boxShadow === "none") return 0;
  let widest = 0;
  // As camadas se separam por vírgula, menos as vírgulas de dentro de `rgba(...)`.
  for (const layer of boxShadow.split(/,(?![^(]*\))/)) {
    const lengths = (layer.match(/-?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?px/gi) ?? []).map((value) => Number.parseFloat(value));
    if (lengths.length < 4) continue;
    const [x, y, blur, spread] = lengths as [number, number, number, number];
    if (x === 0 && y === 0 && blur === 0 && spread > widest) widest = spread;
  }
  return widest;
}

/** O anel está desenhado: contorno de 1 px ou mais, ou sombra sólida de 1 px ou mais. */
export function ringDrawn(style: FocusRingStyle): boolean {
  const outline = style.outlineStyle !== "none" && Number.parseFloat(style.outlineWidth) >= 1;
  return outline || solidRingPx(style.boxShadow) >= 1;
}
