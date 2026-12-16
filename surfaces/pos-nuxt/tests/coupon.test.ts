import { describe, expect, it } from "vitest";

import { buildPosSaleIntent, type POSIntentCartState } from "../app/utils/posIntent";
import { couponRefusalText, normalizeCouponCode } from "~/presentation/coupon";
import { offlineSaleBlockers } from "~/presentation/offlineSales";

const state = (over: Partial<POSIntentCartState> = {}) => ({
  tabRef: "",
  tabSessionKey: "",
  customerName: "",
  customerRef: "",
  customerPhone: "",
  customerTaxId: "",
  invoiceTaxId: "",
  customerEmail: "",
  customerMemoryAction: "",
  fulfillmentType: "pickup",
  deliveryAddress: "",
  deliveryAddressStructured: {},
  deliveryComplement: "",
  deliveryInstructions: "",
  deliveryDate: "",
  deliveryTimeSlot: "",
  deliveryFeeOverrideQ: null,
  orderNotes: "",
  paymentMethod: "cash",
  paymentCollection: "terminal",
  paymentTenders: [],
  tenderedQ: null,
  changeForQ: 0,
  receiptChannels: [],
  receiptEmail: "",
  manualDiscount: null,
  clientRequestId: "pos:cupom",
  items: [{ line_id: "L-cupom001", sku: "PAO", name: "Pão", price_q: 600, qty: 1, notes: "" }],
  ...over,
} as unknown as POSIntentCartState);

describe("cupom no balcão", () => {
  it("o código vai ao servidor como o cadastro o guarda, e nada vai sem cupom", () => {
    expect(normalizeCouponCode(" pao 10 ")).toBe("PAO10");
    expect(buildPosSaleIntent(state({ couponCode: " pao 10 " }))).toMatchObject({ coupon_code: "PAO10" });
    expect(buildPosSaleIntent(state())).not.toHaveProperty("coupon_code");
    expect(buildPosSaleIntent(state({ couponCode: "   " }))).not.toHaveProperty("coupon_code");
  });

  it("a recusa do cupom diz o que aconteceu e o que fazer; outra falha segue o caminho de sempre", () => {
    const refusal = {
      detail: "O cupom PAO10 está fora da validade.",
      error: {
        code: "coupon_expired",
        field: "coupon_code",
        message: "O cupom PAO10 está fora da validade.",
        recovery: "Confira o código com o cliente ou tire o cupom para seguir.",
      },
    };
    expect(couponRefusalText(refusal)).toBe(
      "O cupom PAO10 está fora da validade. Confira o código com o cliente ou tire o cupom para seguir.",
    );
    expect(couponRefusalText({ detail: "Sem preço.", error: { field: "items", message: "Sem preço." } })).toBe("");
    expect(couponRefusalText(null)).toBe("");
  });

  it("sem conexão o cupom espera, com o motivo e a saída", () => {
    const blockers = offlineSaleBlockers({
      saleEnabled: true,
      salesMode: "counter",
      fulfillmentType: "pickup",
      items: [state().items[0]!],
      orderDiscountValue: "",
      couponCode: "PAO10",
      tenderMethods: ["cash"],
      paymentCollection: "terminal",
    });
    expect(blockers).toEqual(["Cupom precisa de conexão. Tire o cupom ou espere a conexão voltar."]);
  });
});
