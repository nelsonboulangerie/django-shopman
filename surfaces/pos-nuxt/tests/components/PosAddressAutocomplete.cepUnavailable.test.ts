// K2 (#3918): a consulta do CEP que não respondia (rede, bloqueio, ViaCEP fora) devolvia
// `null`, e o Recebimento dizia "Não achamos esse CEP. Confira os números": o operador
// conferia números certos, ou concluía que o endereço não existe. Como na loja
// (beta SMS-01), a falha da consulta é nossa e se diz como falha.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import PosAddressAutocomplete from "~/components/PosAddressAutocomplete.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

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
  vi.useRealTimers();
  fetchMock.mockReset();
});

describe("PosAddressAutocomplete: CEP que não respondeu", () => {
  it("diz que não conseguiu consultar, e não manda conferir os números", async () => {
    fetchMock.mockRejectedValue(new Error("ViaCEP fora do ar"));
    const wrapper = await searchCep("86010-360");

    const issue = wrapper.find("[data-pos-address-search-issue]").text();
    expect(issue).toContain("Não conseguimos consultar o CEP agora.");
    expect(issue).not.toContain("Confira os números");
    wrapper.unmount();
  });

  it("o CEP que a ViaCEP diz não existir segue pedindo para conferir", async () => {
    fetchMock.mockResolvedValue({ erro: true });
    const wrapper = await searchCep("86010-999");

    expect(wrapper.find("[data-pos-address-search-issue]").text()).toContain("Não achamos esse CEP.");
    wrapper.unmount();
  });
});
