// Ir às Entregas do Gestor troca a página sem desmontar o PDV: a Tela do cliente não
// pode congelar no último carrinho (DEV-2026-2058).
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";

import { useCustomerDisplayPublisher } from "../../app/composables/useCustomerDisplay";
import { idleCustomerDisplaySnapshot } from "../../app/presentation/customerDisplay";

// O retrato leva a hora: com o relógio parado, os dois lados da comparação têm a mesma.
beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-29T12:00:00Z") }); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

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
