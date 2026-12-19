import type { Page } from "@playwright/test";
import { describe, expect, it } from "vitest";
import { openTab } from "./openTab";

// O PREPARO QUE ABRE A COMANDA, NA LINHA DO TEMPO DOS TRACES DA FILA (#5542). Uma página de
// mentira com os prazos divididos por 100 (3 s viram 30 ms). Nos quatro traces, a grade montou
// ~6 s depois do `goto`; a primeira tentativa não achou a comanda; a segunda a achou no fim do
// prazo, clicou (`click action done`), a venda abriu e o `click` estourou esperando a navegação.

class TimeoutError extends Error {}
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function fakePos({ reloadAfterFirstOpen = false } = {}) {
  const born = Date.now();
  const state = { sale: false, opened: 0, clicksOnSale: 0 };
  const sale = {
    isVisible: async () => state.sale,
    waitFor: async ({ timeout = 0 }: { timeout?: number } = {}) => {
      const until = Date.now() + timeout / 100;
      while (!state.sale) {
        if (Date.now() > until) throw new TimeoutError("waitFor: a venda não abriu");
        await sleep(2);
      }
    },
  };
  const button = {
    click: async ({ timeout = 0 }: { timeout?: number } = {}) => {
      const until = Date.now() + timeout / 100;
      if (state.sale) state.clicksOnSale += 1;
      // O botão da comanda só existe na grade, e a grade monta 60 ms (6 s) depois do goto.
      while (state.sale || Date.now() - born < 60) {
        if (Date.now() > until) throw new TimeoutError("click: a comanda não está na tela");
        await sleep(2);
      }
      state.opened += 1;
      state.sale = true;
      if (reloadAfterFirstOpen && state.opened === 1) setTimeout(() => { state.sale = false; }, 5);
      // O clique que abriu a venda pela primeira vez estoura o prazo esperando a navegação.
      if (state.opened === 1) throw new TimeoutError("click: esperando a navegação");
    },
  };
  const page = {
    getByPlaceholder: () => ({ first: () => sale }),
    getByRole: () => ({ first: () => button }),
  } as unknown as Page;
  return { page, state };
}

describe("openTab: o preparo da geometria abre a comanda e não a procura na venda", () => {
  it("o clique que abriu a venda e estourou o prazo não se repete", async () => {
    const { page, state } = fakePos();
    await openTab(page, /Comanda #15/);
    expect(state).toEqual({ sale: true, opened: 1, clicksOnSale: 0 });
  });

  it("o Vite recarregou depois do clique: o preparo volta à grade e abre de novo", async () => {
    const { page, state } = fakePos({ reloadAfterFirstOpen: true });
    await openTab(page, /Comanda #15/);
    expect(state).toEqual({ sale: true, opened: 2, clicksOnSale: 0 });
  });
});
