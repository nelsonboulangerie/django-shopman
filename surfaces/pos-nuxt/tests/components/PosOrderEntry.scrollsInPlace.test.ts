import { expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosOrderEntry from "~/components/PosOrderEntry.vue";

// #2776: o assistente da encomenda ocupa o lugar da grade de produtos, e quem está acima
// dele corta o que passa da borda (`overflow-hidden`). Com quatro endereços do cliente a
// 1366x768, Voltar e "Montar encomenda" ficavam abaixo da tela, sem rolagem que os
// alcançasse. Regra: o pé do assistente mora dentro de quem rola, preso à altura do lugar,
// com a dica "tem mais abaixo" no fim. Medida: `tests/geometry/savedAddressList.spec.ts`.
const address = (id: number, route: string) => ({
  id, label: "", label_key: "other", label_custom: "", formatted_address: `${route}, ${id}00`,
  route, street_number: `${id}00`, neighborhood: "Centro", city: "Londrina", state_code: "PR",
  postal_code: "86010-000", complement: "", delivery_instructions: "", is_default: id === 1,
});

it("o pé do assistente (Voltar e Montar encomenda) fica dentro de quem rola no lugar da venda", async () => {
  const w = await mountSuspended(PosOrderEntry, {
    props: {
      issue: "address", delivery: true, customerName: "Maria Santos", scheduleLabel: "Amanhã", loading: false,
      fulfillmentOptions: [{ ref: "delivery", label: "Entrega", description: "", requires_address: true }],
      chosenFulfillment: "delivery",
      savedAddresses: [1, 2, 3, 4].map((id) => address(id, `Rua ${id}`)),
    },
  });
  const foot = w.find("[data-order-footer]").element as HTMLElement;
  expect(foot.textContent).toContain("Montar encomenda");

  // Quem rola é um ancestral do pé, dentro do próprio assistente, preso à altura do lugar.
  let scroller: HTMLElement | null = foot.parentElement;
  while (scroller && !scroller.classList.contains("overflow-y-auto")) scroller = scroller.parentElement;
  expect(scroller, "nenhum ancestral do pé rola na vertical").not.toBeNull();
  expect(w.element.contains(scroller!) || w.element === scroller).toBe(true);
  expect(scroller!.classList.contains("h-full") && scroller!.classList.contains("min-h-0")).toBe(true);

  // A dica "tem mais abaixo" mora no fim do mesmo contêiner, depois do pé.
  const sentinel = scroller!.querySelector("[data-more-below-sentinel]");
  expect(sentinel, "sem a dica de que há mais abaixo").not.toBeNull();
  expect(foot.compareDocumentPosition(sentinel!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  w.unmount();
});
