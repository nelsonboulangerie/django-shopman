import { defineComponent, h } from "vue";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

// Limites por dia (n29-mais-de-99): a sugestão vem das vendas e nada vale sem o toque.
// A página entra por glob para o aceite reprovar por asserção onde ela não existe.
const env = installNuxtGlobals();
const pages = import.meta.glob("../../app/pages/recipes/limits.vue");
const composables = import.meta.glob("../../app/composables/useDailyLimits.ts");

const stubs = {
  ...nuxtUiStubs,
  Icon: true,
  NuxtFormField: { template: "<div><slot /></div>" },
  NuxtCard: { template: "<div><slot /></div>" },
  NuxtBadge: { props: ["label"], template: "<span>{{ label }}</span>" },
  NuxtInputNumber: {
    props: ["modelValue"],
    emits: ["update:modelValue"],
    template: "<input :value='modelValue' @input='$emit(\"update:modelValue\", Number($event.target.value))' />",
  },
  NuxtEmpty: true,
  OperatorScreenState: true,
  RecipeHeader: defineComponent({
    props: { title: String, subtitle: String },
    setup: (props) => () => h("header", `${props.title} ${props.subtitle}`),
  }),
};

function croissant(over: Record<string, unknown> = {}) {
  return {
    ref: "croissant", name: "Croissant", status: "pending", status_label: "A aprovar", current: "144", suggested: "85",
    headline: "Sugestão: 85 por dia", current_label: "Vale hoje: 144 por dia",
    basis: ["Em 5 dias dos últimos 12 meses de movimento vendemos 85 ou mais."], decided_display: "", ...over,
  };
}
const decided = croissant({
  status: "decided", status_label: "Decidido", current: "85", current_label: "Vale hoje: 85 por dia",
  decided_display: "Decidido por Maysa, 29/12/2026 09:10",
});

async function open(item = croissant()) {
  expect(Object.keys(pages), "a tela Limites por dia existe").toHaveLength(1);
  const { useDailyLimits } = (await Object.values(composables)[0]!()) as { useDailyLimits: unknown };
  vi.stubGlobal("useDailyLimits", useDailyLimits);
  vi.stubGlobal("useHead", () => {});
  env.fetchData.value = { limits: { items: [item], pending_total: 1 } };
  const page = (await Object.values(pages)[0]!()) as { default: object };
  const wrapper = mount(page.default, { global: { stubs } });
  await flushPromises();
  const button = (label: string) => wrapper.findAll("button").find((node) => node.text() === label);
  return { wrapper, button };
}

const url = "/api/v1/backstage/recipes/limits/croissant/";

describe("Limites por dia", () => {
  beforeEach(() => env.reset());
  enableAutoUnmount(afterEach);

  it("mostra de onde o número saiu e aprova num toque; desfazer volta", async () => {
    const { wrapper, button } = await open();
    expect(wrapper.text()).toContain("1 a aprovar");
    expect(wrapper.text()).toContain("Vale hoje: 144 por dia");
    expect(wrapper.text()).toContain("vendemos 85 ou mais");
    expect(button("Desfazer")).toBeUndefined();

    env.fetchMock.mockResolvedValueOnce({ item: decided });
    await button("Aprovar 85")!.trigger("click");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "POST", body: { limit: "85", seen: "144" } });
    expect(wrapper.text()).toContain("Decidido por Maysa");
    expect(wrapper.text()).toContain("0 a aprovar");

    env.fetchMock.mockResolvedValueOnce({ item: croissant() });
    await button("Desfazer")!.trigger("click");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "DELETE" });
    expect(button("Aprovar 85")).toBeDefined();
  });

  it("manter e outro número também são decisão", async () => {
    const { wrapper, button } = await open(croissant({ current: null, current_label: "Vale hoje: sem limite" }));
    env.fetchMock.mockRejectedValueOnce(new Error("offline"));
    await button("Manter sem limite")!.trigger("click");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "POST", body: { limit: null, seen: null } });
    expect(wrapper.get('[role="alert"]').text()).not.toBe("");
    expect(wrapper.text()).toContain("A aprovar");

    await button("Outro número")!.trigger("click");
    await wrapper.get("input").setValue("60");
    env.fetchMock.mockResolvedValueOnce({ item: decided });
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "POST", body: { limit: "60", seen: null } });
  });
});
