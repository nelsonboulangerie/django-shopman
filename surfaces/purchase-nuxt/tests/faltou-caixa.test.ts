import { describe, expect, it } from "vitest";
import type { Material, MaterialConversion, ReceiptLine, SupplierMaterialCost } from "~/types/purchase";
import { receiptLinePreview, receiptPreferredCostChanges } from "~/presentation/purchase";

// Faltou 1 de 4 caixas e o valor segue o da nota: a caixa custa R$ 220,00, não R$ 293,33.

const manteiga: Material = {
  sku: "MANT", name: "Manteiga", unit: "g", shelfLifeDays: null, isActive: true,
  category: "", stockOnHand: 0, dailyUse: 0, minStock: 0, recipes: [],
};
const caixa: MaterialConversion = {
  id: "cx", materialSku: "MANT", supplierRef: "lat", label: "caixa 5 kg", toBaseFactor: 5000, kind: "conventional", isActive: true,
};
const custo: SupplierMaterialCost = {
  id: "1", materialSku: "MANT", supplierRef: "lat", conversionId: "cx", costQ: 22000, isPreferred: true, updatedAt: "",
};

function preview(patch: Partial<ReceiptLine> = {}) {
  const line: ReceiptLine = {
    id: "l1", materialSku: "MANT", conversionId: "cx", purchaseQty: 3, invoicePurchaseQty: 4, invoiceQty: 4, invoiceUnit: "CX",
    costInput: "880,00", invoiceTotal: "880,00", expiryDate: "", lineNote: "Faltou", checked: false, ...patch,
  };
  return receiptLinePreview(line, "invoice", [manteiga], [caixa])!;
}

const mudou = (patch?: Partial<ReceiptLine>) =>
  receiptPreferredCostChanges([preview(patch)], [custo], "lat", [caixa]).length;

describe("faltou caixa: o preço de cada uma é o da nota", () => {
  it("mostra R$ 44,00 o quilo com o valor da nota ou com o valor corrigido", () => {
    expect(preview().readingCostQ).toBe(4400);
    expect(preview({ costInput: "660,00" }).readingCostQ).toBe(4400);
  });

  it("não pergunta se o custo mudou quando o preço por caixa é o mesmo", () => {
    expect(mudou()).toBe(0);
    expect(mudou({ costInput: "720,00" })).toBe(1);
  });
});
