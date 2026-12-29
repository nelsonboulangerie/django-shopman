// Ir às Entregas do Gestor troca a página sem desmontar o PDV: a Tela do cliente não
// pode congelar no último carrinho (DEV-2026-2018).
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";

import { useCustomerDisplayPublisher } from "../../app/composables/useCustomerDisplay";
import { idleCustomerDisplaySnapshot } from "../../app/presentation/customerDisplay";

afterEach(() => vi.unstubAllGlobals());

it("ao sair da página, a parede volta às boas-vindas; de volta à página viva, a venda reaparece", async () => {
  const said: Array<{ snapshot: unknown }> = [];
  vi.stubGlobal("BroadcastChannel", class {
    onmessage = null;
    postMessage(message: { snapshot: unknown }) { said.push(message); }
    close() {}
  });
  const sale = { ...idleCustomerDisplaySnapshot("Nelson"), venda: "aberta" };
  const page = await mountSuspended(defineComponent({
    setup() { useCustomerDisplayPublisher(ref(sale) as never); return () => h("div"); },
  }));
  expect(said.at(-1)?.snapshot).toEqual(sale);

  window.dispatchEvent(new Event("pagehide"));
  expect(said.at(-1)?.snapshot).toEqual(idleCustomerDisplaySnapshot("Nelson"));

  window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
  expect(said.at(-1)?.snapshot).toEqual(sale);
  page.unmount();
});
