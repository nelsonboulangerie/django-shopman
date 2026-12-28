// Presentation: o código de barras lido com o foco FORA da busca.
//
// Na venda, dígito fora de campo é quantidade da linha (o numpad do carrinho). O
// leitor do balcão também digita, e o EAN lido depois do Esc virava "789" na última
// linha. A rajada se reconhece pela cadência de máquina, a mesma régua da Via Cozinha
// (`ticketScan`): o dígito espera, e se era dedo volta inteiro, na ordem, para a
// quantidade. Só com o tamanho de um código de produto a rajada vira leitura.
//
// Puro de propósito: o intervalo entre teclas entra como número; o relógio e a
// devolução das teclas são do composable (`useProductScanner`).

import { SCAN_KEY_GAP_MAX_MS } from "./ticketScan";

/** O menor código de produto (EAN-8). Menos que isso é gente digitando número. */
export const PRODUCT_CODE_MIN_LENGTH = 8;

export type ProductScanStep =
  /** Não é nosso: a tecla segue o caminho normal. */
  | { kind: "pass" }
  /** Tecla retida: pode ser o leitor. */
  | { kind: "hold" }
  /** Era dedo: devolva `text` e deixe a tecla atual seguir. */
  | { kind: "release"; text: string }
  /** O leitor terminou. Consuma o Enter. */
  | { kind: "code"; code: string };

export interface ProductScanResult {
  /** O que segue retido depois da tecla ("" = nada). */
  held: string;
  step: ProductScanStep;
}

/** O que fazer com uma tecla. `gapMs` é o tempo desde a tecla anterior, qualquer
 *  que ela fosse (Infinity na primeira). */
export function scanProductKey(held: string, key: string, gapMs: number): ProductScanResult {
  const digit = /^[0-9]$/.test(key);
  const inBurst = gapMs <= SCAN_KEY_GAP_MAX_MS;
  if (!held) {
    // Dígito colado em outra tecla é o miolo de outro código (o "1234" de KT-1234-…).
    return digit && !inBurst ? { held: key, step: { kind: "hold" } } : { held: "", step: { kind: "pass" } };
  }
  if (!inBurst) return { held: "", step: { kind: "release", text: held } };
  if (held.length < PRODUCT_CODE_MIN_LENGTH) {
    return digit ? { held: held + key, step: { kind: "hold" } } : { held: "", step: { kind: "release", text: held } };
  }
  // Daqui em diante só o leitor digita assim: o resto da leitura é dele, até o Enter.
  if (key === "Enter") return { held: "", step: { kind: "code", code: held } };
  return key.length === 1 ? { held: held + key, step: { kind: "hold" } } : { held, step: { kind: "pass" } };
}

/** O silêncio fechou a rajada sem Enter: leitor configurado sem ele, ou dedo. */
export function scanProductSilence(held: string): ProductScanStep {
  if (!held) return { kind: "pass" };
  return held.length < PRODUCT_CODE_MIN_LENGTH ? { kind: "release", text: held } : { kind: "code", code: held };
}
