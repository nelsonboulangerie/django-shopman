// As barras de proporção da conferência são a peça canônica de várias partes do Nuxt UI
// (`NuxtProgressGroup`, a mesma da vitrine do kit), não spans com largura à mão:
//
// 1. **o resumo** (`ReceiptConferencePanel`) mede os conferidos e, logo depois, as
//    linhas pendentes, nunca além do que falta conferir, contra o total;
// 2. **a conferência por exceção** (`ReceiptExceptionFlow`) mede o que bate e o que
//    não bate contra o total de itens da nota;
// 3. as duas seguem só visuais (`aria-hidden`): o "4 de 7 conferidos" ao lado já diz
//    o número ao leitor de tela, e a barra não o repete.
import { computed, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import ReceiptConferencePanel from "../../app/components/ReceiptConferencePanel.vue";
import ReceiptExceptionFlow from "../../app/components/ReceiptExceptionFlow.vue";
import { receiptExceptionView, receiptLinePreview } from "../../app/presentation/purchase";
import type { Material, MaterialConversion, ReceiptLine } from "../../app/types/purchase";

vi.stubGlobal("computed", computed);
vi.stubGlobal("ref", ref);
vi.stubGlobal("watch", watch);

type Wrapper = ReturnType<typeof mount>;

function segments(wrapper: Wrapper) {
  const group = wrapper.findComponent({ name: "NuxtProgressGroup" });
  expect(group.exists(), "a barra é o NuxtProgressGroup do Nuxt UI").toBe(true);
  expect(group.attributes("aria-hidden"), "a barra é só visual: o número já está escrito ao lado").toBe("true");
  return group.findAll('[role="progressbar"]').map((segment) => ({
    color: segment.attributes("data-color"),
    value: Number(segment.attributes("aria-valuenow")),
    max: Number(segment.attributes("aria-valuemax")),
  }));
}

function mountPanel(ready: number, total: number, pendingLineCount: number) {
  return mount(ReceiptConferencePanel, {
    props: {
      ready,
      total,
      totalPending: pendingLineCount,
      pendingLineCount,
      mode: "invoice",
      totalCostQ: 0,
      documentLabel: "NF 123",
      blank: false,
      documentBlockers: [],
      supplierBlockers: [],
      volumesStep: "",
      pendingLines: [],
      watchWarnings: [],
      receiptReady: false,
      firstBlocker: null,
      busy: false,
      canReject: true,
      note: "",
    },
    global: { stubs: { Icon: true } },
  });
}

const manteiga: Material = {
  sku: "MANT-SS",
  name: "Manteiga sem sal",
  unit: "kg",
  shelfLifeDays: null,
  isActive: true,
  category: "Frescos",
  stockOnHand: 4,
  dailyUse: 2,
  minStock: 6,
  recipes: [],
};

const caixa: MaterialConversion = {
  id: "caixa", materialSku: "MANT-SS", supplierRef: null, label: "caixa 5 kg", toBaseFactor: 5, kind: "conventional", isActive: true,
};

function line(id: string, purchaseQty: number): ReceiptLine {
  return {
    id,
    materialSku: "MANT-SS",
    conversionId: "caixa",
    purchaseQty,
    invoicePurchaseQty: 4,
    invoiceUnit: "CX",
    costInput: "880,00",
    invoiceTotal: "880,00",
    expiryDate: "",
    lineNote: "",
    checked: false,
  };
}

describe("as barras de proporção da conferência são o NuxtProgressGroup", () => {
  it("o resumo: conferidos e pendentes contra o total", () => {
    expect(segments(mountPanel(4, 7, 2))).toEqual([
      { color: "success", value: 4, max: 7 },
      { color: "error", value: 2, max: 7 },
    ]);
  });

  it("o resumo: as pendentes nunca passam do que falta conferir", () => {
    expect(segments(mountPanel(5, 7, 4)).map((segment) => segment.value)).toEqual([5, 2]);
  });

  it("a conferência por exceção: o que bate e o que não bate contra os itens da nota", () => {
    const previews = [line("l1", 4), line("l2", 4), line("l3", 3)].map(
      (item) => receiptLinePreview(item, "invoice", [manteiga], [caixa])!,
    );
    const view = receiptExceptionView(previews, "invoice", 0, null);
    expect(view.matched.length).toBe(2);
    expect(view.exceptions.length).toBe(1);
    const wrapper = mount(ReceiptExceptionFlow, {
      props: { view, materials: [manteiga], lineCount: 3, totalCostQ: 0, declaredVolumes: 0 },
      global: { stubs: { Icon: true, OperatorDayPicker: true, ReceiptDifference: true } },
    });
    expect(segments(wrapper)).toEqual([
      { color: "success", value: 2, max: 3 },
      { color: "warning", value: 1, max: 3 },
    ]);
  });
});
