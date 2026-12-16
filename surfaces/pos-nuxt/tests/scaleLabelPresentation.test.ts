import { describe, expect, it } from "vitest";

import type { POSProductProjection, POSScaleLabelFormat } from "~/types/pos";
import { ean13CheckDigitOk, readScaleLabel } from "~/presentation/scaleLabel";
import { gramsForLabel } from "~/presentation/weighed";

const PRECO_KG = 8990; // R$ 89,90/kg

function produto(overrides: Partial<POSProductProjection> = {}): POSProductProjection {
  return {
    sku: "QUEIJO-VT",
    name: "Queijo Vale do Testo",
    price_q: PRECO_KG,
    sold_by_weight: true,
    gtin: "",
    ...overrides,
  } as POSProductProjection;
}

/** Monta o EAN-13 com o verificador certo a partir dos 12 primeiros dígitos. */
function ean(first12: string): string {
  let sum = 0;
  for (let i = 0; i < 12; i += 1) sum += Number(first12[i]) * (i % 2 === 0 ? 1 : 3);
  return `${first12}${(10 - (sum % 10)) % 10}`;
}

const FORMATO: POSScaleLabelFormat = { code_digits: 4, value_digits: 6, codes: { "12": "QUEIJO-VT", "13": "PAO-FRANCES" } };
const CATALOGO = [produto(), produto({ sku: "PAO-FRANCES", name: "Pão francês", price_q: 90, sold_by_weight: false })];

describe("etiqueta da balança: 2 CCCC 0 VVVVVV D", () => {
  it("a etiqueta de R$ 28,05 do queijo entra como a linha do diálogo de peso", () => {
    const code = ean("200120002805");
    const read = readScaleLabel(code, FORMATO, CATALOGO);
    expect(read.kind).toBe("ok");
    if (read.kind !== "ok") return;
    expect(read.product.sku).toBe("QUEIJO-VT");
    expect(read.weighed).toEqual({ entry: "label", label_q: 2805, weight_g: gramsForLabel(2805, PRECO_KG) });
  });

  it("o tamanho dos campos vem da loja: código de 6 dígitos e valor de 5", () => {
    const code = ean("200001202805");
    const read = readScaleLabel(code, { code_digits: 6, value_digits: 5, codes: { "12": "QUEIJO-VT" } }, CATALOGO);
    expect(read.kind).toBe("ok");
    if (read.kind === "ok") expect(read.weighed.label_q).toBe(2805);
  });

  it("dígito verificador errado é recusado e diz o que fazer", () => {
    const good = ean("200120002805");
    const bad = `${good.slice(0, 12)}${(Number(good[12]) + 1) % 10}`;
    expect(ean13CheckDigitOk(bad)).toBe(false);
    const read = readScaleLabel(bad, FORMATO, CATALOGO);
    expect(read.kind).toBe("error");
    if (read.kind === "error") expect(read.message).toMatch(/Leia de novo/);
  });

  it("código da balança sem produto ligado é recusado com a saída", () => {
    const read = readScaleLabel(ean("299990002805"), FORMATO, CATALOGO);
    expect(read.kind).toBe("error");
    if (read.kind === "error") expect(read.message).toMatch(/código 9999 da balança não está ligado a nenhum produto.*digite o valor/);
  });

  it("produto que não é vendido por peso é recusado", () => {
    const read = readScaleLabel(ean("200130002805"), FORMATO, CATALOGO);
    expect(read.kind).toBe("error");
    if (read.kind === "error") expect(read.message).toMatch(/Pão francês não é vendido por peso/);
  });

  it("código ligado a SKU que não está no balcão é recusado", () => {
    const read = readScaleLabel(ean("200120002805"), FORMATO, [CATALOGO[1]!]);
    expect(read.kind).toBe("error");
    if (read.kind === "error") expect(read.message).toMatch(/não está à venda neste balcão/);
  });

  it("GTIN de um produto do catálogo que começa com 2 segue a busca, não vira etiqueta", () => {
    const code = ean("200120002805");
    expect(readScaleLabel(code, FORMATO, [produto({ sku: "OUTRO", gtin: code, sold_by_weight: false })]).kind).toBe("none");
  });

  it("código que não tem forma de etiqueta não é etiqueta", () => {
    expect(readScaleLabel("7891234567895", FORMATO, CATALOGO).kind).toBe("none");
    expect(readScaleLabel("queijo", FORMATO, CATALOGO).kind).toBe("none");
  });
});
