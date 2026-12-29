// A lista de Compras recarrega sozinha (outro salvamento, tecla R, volta ao app) e cada
// insumo volta como objeto NOVO, com o mesmo SKU. No meio da digitação, isso não pode
// recomeçar o formulário (DEV-2026-2053).
import { computed, defineComponent, h, reactive, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import PurchaseMaterialFormPanel from "../../app/components/PurchaseMaterialFormPanel.vue";

const Shell = defineComponent({
  name: "OperatorFormShell",
  props: { dirty: Boolean, activeSection: String },
  setup: (_props, { slots }) => () => h("div", slots.default?.()),
});
const ovos = { sku: "OVO-BR", name: "Ovos brancos", unit: "un", shelfLifeDays: 28, isActive: true, category: "Frescos" };
const suppliers = [
  { ref: "granja", displayName: "Granja" },
  { ref: "ceasa", displayName: "Ceasa" },
];

function globals() {
  for (const [name, value] of Object.entries({ computed, ref, reactive, watch })) vi.stubGlobal(name, value);
}
afterEach(() => vi.unstubAllGlobals());

describe("formulário do insumo", () => {
  function abre(mode: string) {
    globals();
    return mount(PurchaseMaterialFormPanel, {
      props: { open: true, mode, source: { ...ovos }, suppliers, conversions: [], costs: [] } as never,
      global: { stubs: { OperatorFormShell: Shell } },
    });
  }
  const valor = (tela: ReturnType<typeof abre>, id: string) => (tela.find(`[data-testid="${id}"]`).element as HTMLInputElement | undefined)?.value;

  it("recarregar com o mesmo SKU guarda o custo e o cadastro digitados", async () => {
    const tela = abre("edit");
    await tela.find('[data-testid="material-name"]').setValue("Ovos vermelhos");
    await tela.find('[data-testid="cost-add"]').trigger("click");
    await tela.find('[data-testid="cost-supplier"]').setValue("ceasa");
    await tela.find('[data-testid="cost-input"]').setValue("18,90");

    await tela.setProps({ source: { ...ovos }, suppliers: suppliers.map((row) => ({ ...row })) } as never);

    expect(valor(tela, "cost-input")).toBe("18,90");
    expect(valor(tela, "cost-supplier")).toBe("ceasa");
    expect(valor(tela, "material-name")).toBe("Ovos vermelhos");
    expect(tela.findComponent(Shell).props()).toMatchObject({ dirty: true, activeSection: "costs" });
  });

  it("outro insumo, ou fechar e abrir, começa do cadastro", async () => {
    const tela = abre("edit");
    await tela.find('[data-testid="material-name"]').setValue("Rascunho");
    await tela.setProps({ source: { ...ovos, sku: "FAR", name: "Farinha" } } as never);
    expect(valor(tela, "material-name")).toBe("Farinha");

    await tela.find('[data-testid="material-name"]').setValue("Rascunho");
    await tela.setProps({ open: false });
    await tela.setProps({ open: true });
    expect(valor(tela, "material-name")).toBe("Farinha");
  });
});
