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
const Origin = defineComponent({ name: "CostOriginFields", emits: ["update:modelValue"], setup: () => () => h("div") });
const eggs = { revision: "r1", sku: "OVO-BR", name: "Ovos brancos", unit: "un", shelfLifeDays: 28, isActive: true, category: "Frescos" };
const box = { id: "c1", materialSku: "OVO-BR", supplierRef: null, label: "caixa 360", toBaseFactor: 360, kind: "conventional", isActive: true };
const suppliers = [{ ref: "granja", displayName: "Granja" }, { ref: "ceasa", displayName: "Ceasa" }];
afterEach(() => vi.unstubAllGlobals());

describe("formulário do insumo", () => {
  function openForm(mode: string, extra = {}) {
    for (const [name, value] of Object.entries({ computed, ref, reactive, watch })) vi.stubGlobal(name, value);
    return mount(PurchaseMaterialFormPanel, {
      props: { open: true, mode, source: { ...eggs }, suppliers, conversions: [], costs: [], ...extra } as never,
      global: { stubs: { OperatorFormShell: Shell, CostOriginFields: Origin } },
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

  it("caso 3: com a embalagem salvando, Editar e Desativar esperam, e o digitado depois fica", async () => {
    const wrapper = openForm("edit", { conversions: [box] });
    const button = (text: string) => wrapper.findAll("button").find((item) => item.text() === text)!;
    await wrapper.find('[data-testid="conversion-add"]').trigger("click");
    await wrapper.find('[data-testid="conversion-label"]').setValue("cartela 30");
    await wrapper.find('[data-testid="conversion-factor"]').setValue("30");
    await wrapper.find('[data-testid="conversion-form"]').trigger("submit");
    await wrapper.setProps({ busy: true });
    expect(["Editar", "Desativar"].map((text) => button(text).attributes("disabled") !== undefined)).toEqual([true, true]);
    expect(wrapper.find('[data-testid="conversion-form"] fieldset').attributes("disabled")).toBeDefined();
    await wrapper.setProps({ savedVersion: 1, busy: false });
    await button("Editar").trigger("click");
    await wrapper.find('[data-testid="conversion-factor"]').setValue("180");
    await button("Desativar").trigger("click");
    await wrapper.setProps({ savedVersion: 2, conversions: [{ ...box, isActive: false }] } as never);
    await wrapper.find('[data-testid="conversion-form"]').trigger("submit");
    expect(wrapper.emitted("save-conversion")!.at(-1)![0]).toMatchObject({ conversionId: "c1", factor: "180", isActive: false });
  });

  it("caso 4: a embalagem do custo desativada trava o Salvar custo até escolher de novo", async () => {
    const wrapper = openForm("edit", { conversions: [box], costs: [{ id: 1, materialSku: "OVO-BR", supplierRef: "ceasa", conversionId: "c1", costQ: 36000 }] });
    await wrapper.findAll("button").filter((item) => item.text() === "Editar")[1]!.trigger("click");
    wrapper.findComponent(Origin).vm.$emit("update:modelValue", { kind: "typed", date: "2026-12-29" });
    const blocked = () => wrapper.find('[data-testid="cost-submit"]').attributes("disabled") !== undefined;
    await wrapper.vm.$nextTick();
    expect(blocked()).toBe(false);
    await wrapper.setProps({ conversions: [{ ...box, isActive: false }] } as never);
    expect(blocked()).toBe(true);
    expect(wrapper.text()).toContain("Escolha a embalagem de novo");
    await wrapper.findAll("button").find((item) => item.text() === "Usar a unidade-base")!.trigger("click");
    expect(blocked()).toBe(false);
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
