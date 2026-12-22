import { beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { mockNuxtImport } from "@nuxt/test-utils/runtime";

// A leitura que falhou não apaga o quadro conhecido (DEV-2026-1557). No 502 de todo
// deploy o `useFetch` do Nuxt zera o `data`; o PDV copiava esse `[]` para o quadro
// compartilhado, e a leitura boa seguinte tocava de novo o "pronto" de toda comanda
// que já tinha tocado ("cada vez que recarrega algo", dono, 22/12).

const { fetchResult, beep } = vi.hoisted(() => ({ fetchResult: { value: null as unknown }, beep: vi.fn() }));
mockNuxtImport("useFetch", () => () => fetchResult.value);
mockNuxtImport("useRequestHeaders", () => () => ({}));
mockNuxtImport("useAlertSound", () => () => ({ beep }));

const tab = (sessionKey: string, ready: boolean) => ({
  ref: sessionKey, display_ref: sessionKey, session_key: sessionKey, state: "in_use", item_count: 2, kitchen_ready: ready,
});
const read = (tabs: unknown[]) => ({ pos: { actions: [], operators: [] }, shift: null, tabs });

async function settle() {
  for (let i = 0; i < 4; i++) await nextTick();
}

describe("PDV: o pronto da comanda depois de uma leitura que falhou", () => {
  beforeEach(() => {
    beep.mockReset();
    usePosTabsState().value = [];
  });

  it("o 502 do deploy e a leitura boa seguinte não tocam de novo a comanda já pronta", async () => {
    const data = ref<unknown>(read([tab("S1", true)]));
    fetchResult.value = { data, pending: ref(false), error: ref(null), refresh: vi.fn() };
    await usePosTerminal();
    usePosKitchenReadyAlert(usePosTabsState());
    await settle();
    expect(beep).not.toHaveBeenCalled();

    data.value = undefined; // a leitura que falhou
    await settle();
    expect(usePosTabsState().value.map((t) => t.session_key)).toEqual(["S1"]);
    data.value = read([tab("S1", true)]);
    await settle();
    expect(beep).not.toHaveBeenCalled();

    // A comanda que fica pronta de verdade depois toca, uma vez.
    data.value = read([tab("S1", true), tab("S2", true)]);
    await settle();
    expect(beep).toHaveBeenCalledTimes(1);
  });
});
