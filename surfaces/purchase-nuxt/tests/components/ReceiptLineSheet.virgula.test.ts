// O teclado da gaveta é o único jeito de digitar a quantidade. A vírgula não fazia nada
// nela: 1 , 5 virava 15, e o queijo vendido por peso não tinha como entrar com 1,5 kg.
import { computed, nextTick, ref } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import ReceiptField from "../../app/components/ReceiptField.vue";
import ReceiptLineSheet from "../../app/components/ReceiptLineSheet.vue";
import { receiptLinePreview } from "../../app/presentation/purchase";
import type { Material, ReceiptLine } from "../../app/types/purchase";

vi.stubGlobal("computed", computed);
vi.stubGlobal("useCoarsePointer", () => ref(false));

const queijo: Material = {
  sku: "QUEIJO", name: "Queijo", unit: "kg", shelfLifeDays: null, isActive: true,
  category: "", stockOnHand: 0, dailyUse: 0, minStock: 0, recipes: [],
};

function abre(patch: Partial<ReceiptLine> = {}) {
  let line: ReceiptLine = {
    id: "l1", materialSku: "QUEIJO", conversionId: null, purchaseQty: 2, costInput: "100,00",
    expiryDate: "", lineNote: "", checked: false, ...patch,
  };
  const preview = () => receiptLinePreview(line, "manual", [queijo], [])!;
  const wrapper = mount(ReceiptLineSheet, {
    props: {
      open: true,
      preview: preview(),
      materials: [queijo],
      conversions: [],
      stockAfter: 0,
      // A página devolve a linha já mudada, como `updateReceiptLine` faz.
      onUpdate: (change: Partial<ReceiptLine>) => {
        line = { ...line, ...change };
        void wrapper.setProps({ preview: preview() });
      },
    },
    global: {
      components: { ReceiptField },
      stubs: { Icon: true, OperatorDayPicker: true, ReceiptConversion: true, ReceiptDifference: true },
    },
    attachTo: document.body,
  });
  const toca = async (...teclas: string[]) => {
    for (const tecla of teclas) {
      document.querySelector<HTMLButtonElement>(`[data-sheet-numpad] [aria-label="${tecla}"]`)!.click();
      await nextTick();
      await nextTick();
    }
  };
  const campo = () => document.querySelector("[data-sheet-qty-field] .text-2xl")!.textContent!.trim();
  return { toca, campo, qty: () => line.purchaseQty };
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("quantidade com vírgula no teclado da gaveta", () => {
  it("1 , 5 é 1,5, e a tela mostra cada passo", async () => {
    const { toca, campo, qty } = abre();
    await nextTick();
    await toca("Dígito 1", "Vírgula");
    expect(campo()).toBe("1,");
    await toca("Dígito 5");
    expect([campo(), qty()]).toEqual(["1,5", 1.5]);
  });

  it("zero depois da vírgula não se perde: 1,05", async () => {
    const { toca, qty } = abre();
    await nextTick();
    await toca("Dígito 1", "Vírgula", "Dígito 0", "Dígito 5");
    expect(qty()).toBe(1.05);
  });

  it("vírgula primeiro é 0,5; a segunda vírgula não faz nada", async () => {
    const { toca, qty } = abre();
    await nextTick();
    await toca("Vírgula", "Vírgula", "Dígito 5");
    expect(qty()).toBe(0.5);
  });

  it("apagar volta um caractere por vez", async () => {
    const { toca, campo, qty } = abre();
    await nextTick();
    await toca("Dígito 1", "Vírgula", "Dígito 5", "Apagar último dígito");
    expect([campo(), qty()]).toEqual(["1,", 1]);
    await toca("Apagar último dígito", "Dígito 2");
    expect(qty()).toBe(12);
  });
});
