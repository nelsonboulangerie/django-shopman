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
  ...nuxtUiStubs, Icon: true, NuxtEmpty: true, OperatorScreenState: true,
  NuxtCard: { template: "<div><slot /></div>" },
  NuxtBadge: { props: ["label"], template: "<span>{{ label }}</span>" },
  RecipeHeader: { props: ["title", "subtitle"], template: "<header>{{ title }} {{ subtitle }}</header>" },
};

function croissant(over: Record<string, unknown> = {}) {
  return {
    ref: "croissant", name: "Croissant", status: "pending", status_label: "A aprovar", current: "144", seen: "144", suggested: "85",
    headline: "Sugestão: 85 por dia", current_label: "Vale hoje: 144 por dia",
    basis: ["Em 5 dias dos últimos 12 meses de movimento vendemos 85 ou mais."], decided_display: "", on_sale: true, ...over,
  };
}
const decided = croissant({
  status: "decided", current: "85", seen: "85", current_label: "Vale hoje: 85 por dia", decided_display: "Decidido por Maysa, 09:10",
});

const pita = croissant({ ref: "pita", name: "Pita", current: "72", seen: "72", suggested: "50" });

async function open(...items: object[]) {
  expect(Object.keys(pages), "a tela Limites por dia existe").toHaveLength(1);
  const code = (await Object.values(composables)[0]!()) as Record<string, unknown>;
  vi.stubGlobal("useDailyLimits", code.useDailyLimits);
  vi.stubGlobal("limitProblem", code.limitProblem);
  vi.stubGlobal("useHead", () => {});
  env.fetchData.value = { limits: { items: items.length ? items : [croissant()], pending_total: 1 } };
  const page = (await Object.values(pages)[0]!()) as { default: object };
  const wrapper = mount(page.default, { global: { stubs } });
  await flushPromises();
  const button = (label: string, card = "croissant") =>
    wrapper.get(`[data-daily-limit="${card}"]`).findAll("button").find((node) => node.text() === label);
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
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "DELETE", body: { seen: "85" } });
    expect(button("Aprovar 85")).toBeDefined();
  });

  it("manter e outro número também são decisão", async () => {
    const { wrapper, button } = await open(croissant({ current: null, seen: "3", current_label: "Vale hoje: sem limite" }));
    env.fetchMock.mockRejectedValueOnce(new Error("offline"));
    await button("Manter sem limite")!.trigger("click");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "POST", body: { limit: null, seen: "3" } });
    expect(wrapper.get('[role="alert"]').text()).not.toBe("");
    expect(wrapper.text()).toContain("A aprovar");

    await button("Outro número")!.trigger("click");
    // O que se digita é o que vai, ou a tela diz por que não aceita antes de gravar.
    for (const typed of ["1.000", "0", "2,555", "oi"]) {
      await wrapper.get("input").setValue(typed);
      expect(wrapper.get("form").text()).toContain("Digite um número maior que zero");
      expect(button("Aprovar este número")!.attributes("disabled")).toBeDefined();
      await wrapper.get("form").trigger("submit");
    }
    expect(env.fetchMock).toHaveBeenCalledTimes(1);
    await wrapper.get("input").setValue("10000,5");
    env.fetchMock.mockResolvedValueOnce({ item: decided });
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(env.fetchMock).toHaveBeenLastCalledWith(url, { method: "POST", body: { limit: "10000,5", seen: "3" } });
  });

  it("gravar um item não descarta nem fecha o formulário do outro", async () => {
    const { wrapper, button } = await open(croissant(), pita);
    const answer = Promise.withResolvers();
    env.fetchMock.mockReturnValueOnce(answer.promise);
    await button("Aprovar 85")!.trigger("click");
    await button("Outro número", "pita")!.trigger("click");
    await wrapper.get("input").setValue("60");
    answer.resolve({ item: decided });
    await flushPromises();
    expect(wrapper.text()).toContain("Decidido por Maysa");
    expect(wrapper.get("input").element.value).toBe("60");
  });

  it("some o Desfazer quando outra pessoa mudou, e diz quando o item saiu de venda", async () => {
    const { wrapper, button } = await open();
    env.fetchMock.mockResolvedValueOnce({ item: { ...decided, on_sale: false } });
    await button("Aprovar 85")!.trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("Este item saiu de venda");
    expect(wrapper.text()).toContain("Vale hoje: 85 por dia");
    expect(button("Desfazer")).toBeDefined();

    env.useFetchMock.mock.results[0]!.value.data.value = { limits: { items: [{ ...decided, decided_display: "Decidido por Bruno, 09:12" }] } };
    await flushPromises();
    expect(button("Desfazer")).toBeUndefined();
  });
});
