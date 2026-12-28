// K2 (#3918): a consulta do CEP que não respondia (rede, limite, serviço fora) devolvia
// `null`, e o Recebimento dizia "Não achamos esse CEP. Confira os números": o operador
// conferia números certos, ou concluía que o endereço não existe. Como na loja
// (beta SMS-01), a falha da consulta é nossa e se diz como falha.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import PosAddressAutocomplete from "~/components/PosAddressAutocomplete.vue";

const { fetchMock, maps } = vi.hoisted(() => ({ fetchMock: vi.fn(), maps: { available: false } }));
mockNuxtImport("$fetch", () => fetchMock);
// O Google que falha: `ensureLoaded` rejeita, e a tela avisa "Digite o CEP".
mockNuxtImport("usePosGoogleMaps", () => () => ({
  isAvailable: computed(() => maps.available),
  ensureLoaded: () => Promise.reject(new Error("Google fora do ar")),
}));

const NOT_FOUND = { status: 404, data: { error: { code: "cep_not_found" } } };

async function searchCep(cep: string) {
  const wrapper = await mountSuspended(PosAddressAutocomplete, {
    props: { modelValue: "", capability: null },
    global: { stubs: { Icon: true } },
  });
  vi.useFakeTimers();
  await wrapper.find("input").setValue(cep);
  await vi.advanceTimersByTimeAsync(350);
  vi.useRealTimers();
  await flushPromises();
  return wrapper;
}

afterEach(() => {
  maps.available = false;
  vi.useRealTimers();
  fetchMock.mockReset();
});

describe("PosAddressAutocomplete: CEP que não respondeu", () => {
  it("diz que não conseguiu consultar, e não manda conferir os números", async () => {
    fetchMock.mockRejectedValue({ status: 502, data: { detail: "fora do ar" } });
    const wrapper = await searchCep("86010-360");

    const issue = wrapper.find("[data-pos-address-search-issue]").text();
    expect(issue).toContain("Não conseguimos consultar o CEP agora.");
    expect(issue).not.toContain("Confira os números");
    wrapper.unmount();
  });

  it("o CEP que o servidor diz não existir segue pedindo para conferir", async () => {
    fetchMock.mockRejectedValue(NOT_FOUND);
    const wrapper = await searchCep("86010-999");

    expect(wrapper.find("[data-pos-address-search-issue]").text()).toContain("Não achamos esse CEP.");
    wrapper.unmount();
  });

  it("com o Google e o CEP fora, diz que o CEP não respondeu, e não manda digitar o CEP", async () => {
    maps.available = true;
    fetchMock.mockRejectedValue({ status: 502, data: { detail: "fora do ar" } });
    const wrapper = await searchCep("86010-360");

    const issue = wrapper.find("[data-pos-address-search-issue]");
    expect(issue.exists()).toBe(true);
    expect(issue.text()).toContain("Não conseguimos consultar o CEP agora.");
    wrapper.unmount();
  });

  it("com o Google fora e o CEP inexistente, pede para conferir os números", async () => {
    maps.available = true;
    fetchMock.mockRejectedValue(NOT_FOUND);
    const wrapper = await searchCep("86010-999");

    const issue = wrapper.find("[data-pos-address-search-issue]");
    expect(issue.exists()).toBe(true);
    expect(issue.text()).toContain("Não achamos esse CEP.");
    wrapper.unmount();
  });
});
