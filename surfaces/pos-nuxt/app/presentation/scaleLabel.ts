// Presentation — a etiqueta da balança (EAN-13 de circulação restrita, prefixo 2).
//
// A balança etiquetadora imprime um código de barras com o código do produto NA
// BALANÇA e o valor total da peça. O leitor do balcão digita esse código na busca
// e manda Enter, como faz com qualquer código de barras. Aqui o código vira a MESMA
// linha que o diálogo de peso produz (`{entry: "label", label_q}`): o valor da
// etiqueta vira peso pelo preço do quilo do catálogo, e o servidor recalcula
// (`shop/services/weighed_sale.py`). Nada aqui vira preço.
//
// O formato (quantos dígitos tem o código e quantos tem o valor) e a tabela código
// da balança → SKU vêm da loja (`POSProjection.scale_label`, lido de
// `Shop.defaults.pos.scale_label`). Padrão: `2 CCCC 0 VVVVVV D`.

import type { POSProductProjection, POSScaleLabelFormat, POSWeighedEntry } from "~/types/pos";
import { formatBRL } from "../../../operator-kit/app/utils/money";
import { weighedEntryFor, weighedPreview } from "./weighed";

const DEFAULT_FORMAT: POSScaleLabelFormat = { code_digits: 4, value_digits: 6, codes: {} };
const SCALE_LABEL = /^2\d{12}$/;

export type ScaleLabelRead =
  /** Não é etiqueta de balança: a busca segue o caminho de sempre. */
  | { kind: "none" }
  /** Era etiqueta de balança e não entra: a frase diz o que houve e o que fazer. */
  | { kind: "error"; message: string }
  /** A peça entra pelo valor da etiqueta. `note` avisa quando a linha ficou abaixo do impresso. */
  | { kind: "ok"; product: POSProductProjection; weighed: POSWeighedEntry; note: string };

/** O código tem a forma de etiqueta de balança (13 dígitos começando por 2)? */
export function isScaleLabelCode(raw: string): boolean {
  return SCALE_LABEL.test(String(raw || "").trim());
}

/** O dígito verificador do EAN-13 confere? Pesos 1 e 3 alternados nos 12 primeiros. */
export function ean13CheckDigitOk(code: string): boolean {
  if (!/^\d{13}$/.test(code)) return false;
  let sum = 0;
  for (let i = 0; i < 12; i += 1) sum += Number(code[i]) * (i % 2 === 0 ? 1 : 3);
  return (10 - (sum % 10)) % 10 === Number(code[12]);
}

/** O código da balança e o valor em centavos, pelo formato da loja. */
export function splitScaleLabel(code: string, format: POSScaleLabelFormat): { scaleCode: string; valueQ: number } {
  const scaleCode = String(Number(code.slice(1, 1 + format.code_digits)));
  const valueQ = Number(code.slice(12 - format.value_digits, 12));
  return { scaleCode, valueQ };
}

/**
 * O que o leitor trouxe, lido como etiqueta de balança. Um código igual ao GTIN de
 * um produto do catálogo NÃO é etiqueta (o 2 também abre código interno de
 * embalagem): esse segue a busca e acha o produto pelo GTIN.
 */
export function readScaleLabel(
  raw: string,
  format: POSScaleLabelFormat | null | undefined,
  products: POSProductProjection[],
): ScaleLabelRead {
  const code = String(raw || "").trim();
  if (!isScaleLabelCode(code)) return { kind: "none" };
  if (products.some((product) => product.gtin === code)) return { kind: "none" };
  if (!ean13CheckDigitOk(code)) {
    return {
      kind: "error",
      message: "A etiqueta não foi lida inteira. Leia de novo ou toque no produto e digite o valor da etiqueta.",
    };
  }
  const shape = format && format.code_digits ? format : DEFAULT_FORMAT;
  const { scaleCode, valueQ } = splitScaleLabel(code, shape);
  const sku = (shape.codes || {})[scaleCode];
  if (!sku) {
    return {
      kind: "error",
      message: `O código ${scaleCode} da balança não está ligado a nenhum produto. Toque no produto e digite o valor da etiqueta; o gerente liga o código no cadastro da loja.`,
    };
  }
  const product = products.find((entry) => entry.sku === sku);
  if (!product) {
    return {
      kind: "error",
      message: `O código ${scaleCode} da balança aponta para ${sku}, que não está à venda neste balcão. Confira a peça com o gerente.`,
    };
  }
  if (!product.sold_by_weight) {
    return {
      kind: "error",
      message: `${product.name} não é vendido por peso. Confira a peça; se estiver certa, o gerente corrige o código ${scaleCode} da balança.`,
    };
  }
  if (valueQ <= 0) {
    return {
      kind: "error",
      message: `A etiqueta de ${product.name} saiu sem valor. Toque no produto e digite o valor impresso.`,
    };
  }
  const preview = weighedPreview({
    kind: "label",
    buffer: (valueQ / 100).toFixed(2).replace(".", ","),
    pricePerKgQ: product.price_q,
  });
  if (!preview.ok) {
    return {
      kind: "error",
      message: `${product.name}, etiqueta de ${formatBRL(valueQ)}: ${preview.error || "não vira peso. Confira a etiqueta."}`,
    };
  }
  return { kind: "ok", product, weighed: weighedEntryFor("label", preview), note: preview.gapNote };
}
