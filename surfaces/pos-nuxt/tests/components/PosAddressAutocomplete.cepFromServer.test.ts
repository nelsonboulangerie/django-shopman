// A consulta de CEP é uma só na casa (DEV-2026-1821): o PDV pergunta ao servidor, como a
// loja, e o navegador do balcão não fala mais com serviço de CEP de terceiro.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import PosAddressAutocomplete from "~/components/PosAddressAutocomplete.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("usePosGoogleMaps", () => () => ({
  isAvailable: computed(() => false),
  ensureLoaded: () => Promise.reject(new Error("sem Google")),
}));

const FOUND = {
  route: "Rua Pará", neighborhood: "Centro", city: "Londrina", state_code: "PR",
  postal_code: "86010-450", formatted_address: "Rua Pará, Centro, Londrina/PR",
};

async function searchCep(cep: string) {
  const wrapper = await mountSuspended(PosAddressAutocomplete, {
    props: { modelValue: "", capability: null },
    global: { stubs: { Icon: true } },
  });
  await wrapper.find("input").setValue(cep);
  await wrapper.find("input").trigger("keydown", { key: "Enter" });
  await flushPromises();
  return wrapper;
}

afterEach(() => { fetchMock.mockReset(); });

describe("PosAddressAutocomplete: o CEP se consulta pelo servidor", () => {
  it("manda só o CEP ao servidor e entrega o endereço ao formulário", async () => {
    fetchMock.mockResolvedValue(FOUND);
    const wrapper = await searchCep("86010-450");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/geocode/cep/",
      expect.objectContaining({ method: "POST", body: { cep: "86010450" } }),
    );
    expect(wrapper.emitted("selected")?.[0]?.[0]).toMatchObject({ ...FOUND, country_code: "BR", is_verified: false });
    expect(wrapper.find("[data-pos-address-search-issue]").exists()).toBe(false);
    wrapper.unmount();
  });

  it.each([
    ["o CEP não existe", { status: 404, data: { error: { code: "cep_not_found" } } }, "Não achamos esse CEP."],
    ["o serviço não respondeu", { status: 502, data: { detail: "fora" } }, "Não conseguimos consultar o CEP agora."],
    ["muitas consultas seguidas", { status: 429, data: { detail: "limite" } }, "Não conseguimos consultar o CEP agora."],
    ["rota fora no meio do deploy", { status: 404, data: null }, "Não conseguimos consultar o CEP agora."],
  ])("%s: diz o que houve", async (_case, failure, phrase) => {
    fetchMock.mockRejectedValue(failure);
    const wrapper = await searchCep("86010-999");

    expect(wrapper.find("[data-pos-address-search-issue]").text()).toContain(phrase);
    expect(wrapper.emitted("selected")).toBeUndefined();
    wrapper.unmount();
  });
});
