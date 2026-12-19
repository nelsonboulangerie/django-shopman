// O teclado da contagem da gaveta (Fim do dia, Fechar caixa; DEV-2026-1444). A 375 px a
// célula da coluna da direita tem 80 px e "Observação", "Anterior" e "Próxima" passavam
// dela (medido com o CSS real: `tests/geometry/drawerNumpadLabels.spec.ts`). Regra do
// dono (D6): o rótulo completo, depois o curto escrito à mão, depois só o ícone, com o
// nome no aria e na dica; peças irmãs de mesma altura (D5). O mecanismo é o do kit, o
// rótulo que cabe (`OperatorButton` numa célula contêiner), o mesmo das células da
// comanda. Aqui se prova o contrato no DOM; a largura de verdade, na trava de geometria.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { describe, expect, it } from "vitest";

import PosDenominationCounter from "~/components/PosDenominationCounter.vue";
import type { POSChangeDenomination } from "~/types/pos";

const denominations: POSChangeDenomination[] = [
  { q: 5000, label: "50", shape: "note" },
  { q: 50, label: "0,50", shape: "coin" },
];

async function sideKeys() {
  const wrapper = await mountSuspended(PosDenominationCounter, { props: { denominations, layout: "corridor" } });
  const cells = wrapper.findAll("[data-drawer-numpad] > *").filter((_, i) => i % 4 === 3);
  const keys = cells.map((cell) => {
    const button = cell.element.matches("button") ? cell : cell.find("button");
    return { cell, button, name: button.text().trim(), icon: button.find(".iconify, svg, [class*='i-lucide']").exists() };
  });
  return { wrapper, keys };
}

describe("teclado da gaveta: a coluna da direita cabe na célula", () => {
  it("cada tecla com ícone encolhe pela largura da PRÓPRIA célula, e o nome fica no aria e na dica", async () => {
    const { wrapper, keys } = await sideKeys();
    expect(keys.map((k) => k.name)).toEqual(["Anterior", "Próxima", "Limpar", "Observação"]);
    const withIcon = keys.filter((k) => k.icon);
    expect(withIcon.map((k) => k.name)).toEqual(["Anterior", "Próxima", "Observação"]);
    for (const { cell, button, name } of withIcon) {
      // A célula é o contêiner: o rótulo mede a largura dela, não a da janela.
      expect(cell.classes().some((c) => c === "op-fit-scope" || c === "@container"), `${name}: a célula não é contêiner`).toBe(true);
      // O botão está na escada do kit (completo, curto, só ícone) e diz o nome inteiro.
      expect(button.attributes("data-op-fit"), `${name}: o rótulo não encolhe`).toBeTruthy();
      expect([button.attributes("aria-label"), button.attributes("title")], name).toEqual([name, name]);
    }
    wrapper.unmount();
  });

  it("as quatro teclas são irmãs de mesma altura e seguem fazendo o que faziam", async () => {
    const { wrapper, keys } = await sideKeys();
    for (const { button, name } of keys) expect(button.classes(), name).toContain("h-16");
    const [previous, next, clear, note] = keys.map((k) => k.button);
    const press = (n: number) => wrapper.find(`[aria-label="Dígito ${n}"]`).trigger("click");
    const total = () => (wrapper.vm as unknown as { totalQ: number }).totalQ;
    await press(2); // 2 × R$ 50 na primeira linha
    expect(total()).toBe(10000);
    await next!.trigger("click");
    await press(3); // Próxima: 3 × R$ 0,50 na segunda
    expect(total()).toBe(10150);
    await previous!.trigger("click");
    await clear!.trigger("click"); // Anterior volta à primeira, e Limpar apaga só ela
    expect(total()).toBe(150);
    await note!.trigger("click");
    expect(wrapper.emitted("note")).toHaveLength(1);
    wrapper.unmount();
  });
});
