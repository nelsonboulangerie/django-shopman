import { describe, expect, it } from "vitest";
import type { Material, MaterialConversion, ReceiptLine } from "~/types/purchase";
import { receiptLineForMaterial, receiptLinePreview } from "~/presentation/purchase";

// A nota é lida antes de alguém dizer que insumo é aquele. "10 UN" de fermento contado
// em g entravam como 10 g, porque a linha guardava o "não precisa de embalagem" da leitura.

const base = { shelfLifeDays: null, isActive: true, category: "", stockOnHand: 0, dailyUse: 0, minStock: 0, recipes: [] };
const fermento: Material = { ...base, sku: "FERMENTO", name: "Fermento fresco", unit: "g" };
const sache: Material = { ...base, sku: "SACHE", name: "Fermento sachê", unit: "un" };
const quilos: MaterialConversion = {
  id: "quilos", materialSku: "FERMENTO", supplierRef: "", label: "quilos", toBaseFactor: 1000, kind: "conventional", isActive: true,
};
const caixa: MaterialConversion = { ...quilos, id: "caixa", label: "caixa 5 kg", toBaseFactor: 5000 };

function nota(patch: Partial<ReceiptLine> = {}): ReceiptLine {
  return {
    id: "nfe-1",
    materialSku: "",
    suggestedMaterialSku: "FERMENTO",
    conversionId: null,
    requiresConversion: false,
    conversionSuggestion: { label: "Un 500 g", factor: "500", kind: "conventional", source: "product-description", note: "" },
    purchaseQty: 10,
    purchaseQtyEdited: false,
    invoicePurchaseQty: 10,
    invoiceQty: 10,
    invoiceUnit: "UN",
    invoiceUnitFactors: { un: "1", dz: "0.083333" },
    costInput: "60,00",
    invoiceTotal: "60,00",
    expiryDate: "",
    lineNote: "",
    checked: false,
    ...patch,
  };
}

function escolhe(line: ReceiptLine, material: Material, conversions: MaterialConversion[] = []): ReceiptLine {
  return { ...line, ...receiptLineForMaterial(line, material.sku, material.unit, conversions) };
}

const bloqueios = (line: ReceiptLine) =>
  receiptLinePreview(line, "invoice", [fermento, sache], [quilos, caixa])!
    .warnings.filter((warning) => warning.tone === "block").map((warning) => warning.key);

describe("escolher o insumo refaz a pergunta da embalagem", () => {
  it("10 UN de insumo em g: bloqueia e oferece a conta que a nota já deu", () => {
    const line = escolhe(nota(), fermento);
    expect(bloqueios(line)).toEqual(["confirm-conversion"]);
    expect(line.conversionSuggestion?.factor).toBe("500");
  });

  it("não escolhe sozinha uma embalagem cadastrada: 10 UN não são 10 quilos", () => {
    expect(escolhe(nota(), fermento, [quilos]).conversionId).toBeNull();
  });

  it("insumo em un não precisa de embalagem, e a sugestão do outro insumo sai", () => {
    const line = escolhe(nota(), sache);
    expect(bloqueios(line)).toEqual([]);
    expect(line.conversionSuggestion).toBeNull();
  });

  it("nota em KG de insumo em g mostra 5.000 g, e não 5 g", () => {
    const line = escolhe(
      nota({ invoiceUnit: "KG", invoiceUnitFactors: { mg: "1000000", g: "1000", kg: "1" }, invoiceQty: 5, purchaseQty: 5, invoicePurchaseQty: 5 }),
      fermento,
      [quilos],
    );
    expect([line.purchaseQty, line.invoicePurchaseQty, line.conversionId]).toEqual([5000, 5000, null]);
  });

  it("a quantidade que a pessoa digitou fica como está", () => {
    expect(escolhe(nota({ purchaseQty: 8, purchaseQtyEdited: true }), fermento).purchaseQty).toBe(8);
  });

  it("nota em caixa continua com a embalagem cadastrada", () => {
    const line = escolhe(nota({ invoiceUnit: "CX", invoiceUnitFactors: {}, requiresConversion: true }), fermento, [caixa]);
    expect(line.conversionId).toBe("caixa");
  });
});
