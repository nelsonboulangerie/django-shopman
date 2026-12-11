import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { computed, defineComponent, h, nextTick, ref, watch } from "vue";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { nuxtUiStubs } from "../support/nuxtUiStubs";
import IngredientPicker from "../../app/components/IngredientPicker.vue";
import type { IngredientOptionProjection } from "../../app/types/recipeBook";

// O Nuxt UI 4.13 limpa o termo de busca ANTES de avisar da escolha. O picker
// guarda a última lista com linhas e resolve a opção escolhida por ela: sem
// isso, o `select` não sai e o item perde unidade, ficha e quantidade padrão.
// Este teste executa o caminho: digita, o vendor limpa a lista, a escolha chega
// e o `select` ainda leva a opção inteira.

const levain: IngredientOptionProjection = {
  sku: "LEVAIN",
  name: "Levain",
  unit: "g",
  role: "preparation",
  has_recipe: true,
  recipe_version_ref: "levain@4",
  default_quantity: { value: "20", unit: "%" },
  default_composition: "single",
};

let options = ref<IngredientOptionProjection[]>([]);
const search = vi.fn((value: string) => {
  if (!value.trim()) options.value = [];
});
const reset = vi.fn(() => {
  options.value = [];
});

const SelectMenuStub = defineComponent({
  name: "NuxtSelectMenu",
  props: {
    items: { type: Array as () => { value: string; label: string }[], default: () => [] },
    searchTerm: { type: String, default: "" },
  },
  emits: ["update:modelValue", "update:searchTerm"],
  setup(_, { slots }) {
    return () => h("div", { "data-select-menu": "" }, slots.empty?.());
  },
});

beforeEach(() => {
  options = ref([{ ...levain }]);
  search.mockClear();
  reset.mockClear();
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("nextTick", nextTick);
  vi.stubGlobal("useIngredientSearch", () => ({
    options,
    pending: ref(false),
    run: vi.fn(),
    search,
    reset,
  }));
  vi.stubGlobal("useTouchPointer", () => ref(false));
  vi.stubGlobal("useRecipeBookAccess", () => ({ access: ref({ purchase_url: "" }) }));
  vi.stubGlobal("useOperatorAppLink", () => ({ attrsFor: () => ({}) }));
});
afterEach(() => vi.unstubAllGlobals());
enableAutoUnmount(afterEach);

describe("IngredientPicker: a escolha sobrevive ao Nuxt UI limpar a busca", () => {
  it("emite select com a opção da última lista quando o termo já foi limpo", async () => {
    const wrapper = mount(IngredientPicker, {
      props: { modelValue: "" },
      global: { stubs: { ...nuxtUiStubs, NuxtSelectMenu: SelectMenuStub } },
    });
    await flushPromises();
    const menu = wrapper.findComponent(SelectMenuStub);
    expect(menu.props("items")).toHaveLength(1);

    menu.vm.$emit("update:searchTerm", "lev");
    await nextTick();
    expect(menu.props("items")).toHaveLength(1);

    menu.vm.$emit("update:searchTerm", "");
    await nextTick();
    expect(menu.props("items")).toHaveLength(0);

    menu.vm.$emit("update:modelValue", "LEVAIN");
    await nextTick();

    expect(wrapper.emitted("update:modelValue")?.at(-1)).toEqual(["LEVAIN"]);
    expect(wrapper.emitted("select")?.at(-1)?.[0]).toEqual(levain);
  });

  it("o e2e do toast usa o localizador que aceita pt-BR e inglês", () => {
    const arquivo = readFileSync(
      resolve(process.cwd(), "../orders-nuxt/tests/e2e/deliveriesHouseRide.spec.ts"),
      "utf8",
    );
    const codigo = arquivo
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .split("\n")
      .filter((linha) => !linha.trim().startsWith("//"))
      .join("\n");
    expect(codigo).toContain('await expect(page.getByRole("region", { name: /Notifica/ })');
    expect(codigo).toContain(
      '.getByText("Este dispositivo não tem impressora. A via sai no dispositivo que tem impressora.")).toBeVisible();',
    );
    expect(codigo).toContain(
      'test("Imprimir a via sem impressora diz o motivo e não mexe na corrida (#2406)"',
    );
  });
});
