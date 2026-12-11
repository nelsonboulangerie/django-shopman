import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { computed, defineComponent, h, nextTick, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import IngredientPicker from "../../app/components/IngredientPicker.vue";
import type { IngredientOptionProjection } from "../../app/types/recipeBook";

// O Nuxt SelectMenu do 4.13 limpa a busca antes de avisar da escolha. O picker guarda a
// última lista com linhas para não perder a opção: sem ela, o `select` não sai e o item
// fica sem unidade, ficha e quantidade padrão. A auditoria #4839 pediu o teste que
// simula essa ordem; o e2e recipeCrud é a observação no navegador.
const levain: IngredientOptionProjection = {
  sku: "LEVAIN",
  name: "Levain",
  unit: "kg",
  role: "ingredient",
  has_recipe: true,
  recipe_version_ref: "levain@1",
  default_quantity: { quantity_q: 500, unit: "kg" },
  default_composition: "",
};

let options = ref<IngredientOptionProjection[]>([]);

const SelectMenuStub = defineComponent({
  name: "NuxtSelectMenu",
  props: { items: { type: Array, default: () => [] } },
  emits: ["update:modelValue"],
  setup(_, { emit }) {
    return () =>
      h(
        "button",
        { "data-select": "", onClick: () => emit("update:modelValue", "LEVAIN") },
        "Escolher Levain",
      );
  },
});

const stubs = {
  NuxtSelectMenu: SelectMenuStub,
  NuxtBadge: true,
  NuxtButton: true,
};

beforeEach(() => {
  options = ref([levain]);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("nextTick", nextTick);
  vi.stubGlobal("useIngredientSearch", () => ({
    options,
    pending: ref(false),
    run: vi.fn(),
    search: vi.fn(),
    reset: vi.fn(),
  }));
  vi.stubGlobal("useTouchPointer", () => false);
  vi.stubGlobal("useRecipeBookAccess", () => ({ access: ref({ purchase_url: "" }) }));
  vi.stubGlobal("useOperatorAppLink", () => ({ attrsFor: () => ({}) }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

it("resolve a escolha pela última lista quando o vendor limpa a busca antes de avisar", async () => {
  // A ficha do reparo registra a decisão que esta trava executa; sem ela, o aceite falha no main.
  const caminhoDaFicha = resolve(process.cwd(), "../../docs/frentes/DEV-2026-1064.md");
  const ficha = existsSync(caminhoDaFicha) ? readFileSync(caminhoDaFicha, "utf8") : "";
  expect(ficha).toContain("## Decisões da auditoria #4839");
  expect(ficha).toContain("optionFor(value, lastItems.value)");

  const wrapper = mount(IngredientPicker, {
    props: { modelValue: "" },
    global: { stubs },
  });
  const menu = wrapper.findComponent(SelectMenuStub);
  expect(menu.props("items")).toHaveLength(1);

  // A ordem do 4.13: a lista buscada já está vazia quando update:model-value chega.
  options.value = [];
  await nextTick();
  expect(menu.props("items")).toHaveLength(0);

  await wrapper.get("[data-select]").trigger("click");

  expect(wrapper.emitted("update:modelValue")).toEqual([["LEVAIN"]]);
  expect(wrapper.emitted("select")).toEqual([[levain]]);
});
