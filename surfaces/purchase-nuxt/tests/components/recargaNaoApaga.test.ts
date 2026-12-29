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
  emits: ["save"],
  setup: (_props, { slots }) => () => h("div", slots.default?.()),
});
const eggs = { revision: "r1", sku: "OVO-BR", name: "Ovos brancos", unit: "un", shelfLifeDays: 28, isActive: true, category: "Frescos" };
const suppliers = [{ ref: "granja", displayName: "Granja" }, { ref: "ceasa", displayName: "Ceasa" }];
afterEach(() => vi.unstubAllGlobals());

describe("formulário do insumo", () => {
  function openForm(mode: string) {
    for (const [name, value] of Object.entries({ computed, ref, reactive, watch })) vi.stubGlobal(name, value);
    return mount(PurchaseMaterialFormPanel, {
      props: { open: true, mode, source: { ...eggs }, suppliers, conversions: [], costs: [] } as never,
      global: { stubs: { OperatorFormShell: Shell } },
    });
  }
  const fieldValue = (wrapper: ReturnType<typeof openForm>, id: string) => (wrapper.findAll(`[data-testid="${id}"]`)[0]?.element as HTMLInputElement | undefined)?.value;

  it("recarregar com o mesmo SKU guarda o custo e o cadastro digitados", async () => {
    const wrapper = openForm("edit");
    await wrapper.find('[data-testid="material-name"]').setValue("Ovos vermelhos");
    await wrapper.find('[data-testid="cost-add"]').trigger("click");
    await wrapper.find('[data-testid="cost-supplier"]').setValue("ceasa");
    await wrapper.find('[data-testid="cost-input"]').setValue("18,90");

    await wrapper.setProps({ source: { ...eggs }, suppliers: suppliers.map((row) => ({ ...row })) } as never);

    expect(fieldValue(wrapper, "cost-input")).toBe("18,90");
    expect(fieldValue(wrapper, "cost-supplier")).toBe("ceasa");
    expect(fieldValue(wrapper, "material-name")).toBe("Ovos vermelhos");
    expect(wrapper.findComponent(Shell).props()).toMatchObject({ dirty: true, activeSection: "costs" });
  });

  it("salvar a embalagem não fecha o custo em digitação nem esconde o cadastro por salvar", async () => {
    const wrapper = openForm("edit");
    await wrapper.find('[data-testid="material-name"]').setValue("Ovos vermelhos");
    await wrapper.find('[data-testid="cost-add"]').trigger("click");
    await wrapper.find('[data-testid="cost-input"]').setValue("18,90");
    await wrapper.find('[data-testid="conversion-add"]').trigger("click");
    await wrapper.find('[data-testid="conversion-label"]').setValue("cartela 30");
    await wrapper.find('[data-testid="conversion-factor"]').setValue("30");
    await wrapper.find('[data-testid="conversion-form"]').trigger("submit");
    await wrapper.setProps({ savedVersion: 1 });

    expect(fieldValue(wrapper, "cost-input")).toBe("18,90");
    expect(wrapper.find('[data-testid="conversion-form"]').exists()).toBe(false);
    expect(wrapper.findComponent(Shell).props("dirty")).toBe(true);
  });

  it.each([
    ["só o custo ou o estoque mudou: vai a revisão nova", { revision: "r2" }, "r2"],
    ["outra pessoa mudou o cadastro: vai a da abertura, e o servidor recusa", { revision: "r2", name: "Ovos caipiras" }, "r1"],
  ])("%s", async (_label, changes, revision) => {
    const wrapper = openForm("edit");
    await wrapper.find('[data-testid="material-category"]').setValue("Ovos");
    await wrapper.setProps({ source: { ...eggs, ...changes } } as never);
    wrapper.findComponent(Shell).vm.$emit("save");
    expect(wrapper.emitted("save")?.at(-1)?.[0]).toMatchObject({ category: "Ovos", expectedRevision: revision });
  });

  it("outro insumo, ou fechar e abrir, começa do cadastro", async () => {
    const wrapper = openForm("edit");
    await wrapper.find('[data-testid="material-name"]').setValue("Rascunho");
    await wrapper.setProps({ source: { ...eggs, sku: "FAR", name: "Farinha" } } as never);
    expect(fieldValue(wrapper, "material-name")).toBe("Farinha");

    await wrapper.find('[data-testid="material-name"]').setValue("Rascunho");
    await wrapper.setProps({ open: false });
    await wrapper.setProps({ open: true });
    expect(fieldValue(wrapper, "material-name")).toBe("Farinha");
  });
});
