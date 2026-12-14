import { describe, expect, it } from "vitest";
import { nextTick, reactive } from "vue";
import { mount } from "@vue/test-utils";

import CatalogMatrixHarness from "./fixtures/CatalogMatrixHarness.vue";
import type { CatalogRowProjection } from "../../app/types/catalog";

// DEV-2026-1185 (#5149): a matriz do Catálogo era redesenhada inteira a cada toque no
// painel do produto. O molde (`fixtures/CatalogMatrixHarness.vue`) tem a mesma forma da
// página: estado da página, tabela com slot de nome calculado e célula que lê o
// "ocupado" por chave. Conta-se cada desenho.

const rows = (names: Record<string, string>) =>
  Object.entries(names).map(([sku, name]) => ({ sku, name }) as CatalogRowProjection);

function matrix() {
  const count: Record<string, number> = {};
  const drawn = (what: string) => {
    count[what] = (count[what] ?? 0) + 1;
    return "";
  };
  const busy = reactive(new Set<string>());
  const panel = reactive({ open: true });
  const wrapper = mount(CatalogMatrixHarness, {
    props: {
      rows: rows({ PAO: "Pão", BOLO: "Bolo", CHA: "Chá" }),
      columns: ["web", "ifood"],
      busy,
      panel,
      drawn,
    },
  });
  return { wrapper, count, busy, panel };
}

describe("a célula da matriz do Catálogo tem o próprio render", () => {
  it("desenha cada célula uma vez", () => {
    const { count } = matrix();
    expect(count).toEqual({
      table: 1,
      "PAO@web": 1,
      "PAO@ifood": 1,
      "BOLO@web": 1,
      "BOLO@ifood": 1,
      "CHA@web": 1,
      "CHA@ifood": 1,
    });
  });

  it("uma célula ocupada redesenha só ela, não a tabela nem as outras", async () => {
    const { wrapper, count, busy } = matrix();
    busy.add("BOLO@web");
    await nextTick();
    expect(wrapper.get('[data-cell="BOLO@web"]').attributes("data-busy")).toBe("true");
    expect(count).toEqual({
      table: 1,
      "PAO@web": 1,
      "PAO@ifood": 1,
      "BOLO@web": 2,
      "BOLO@ifood": 1,
      "CHA@web": 1,
      "CHA@ifood": 1,
    });
  });

  it("estado da página (o painel do produto fecha) não redesenha a tabela", async () => {
    const { wrapper, count, panel } = matrix();
    panel.open = false;
    await nextTick();
    expect(wrapper.get("main").attributes("data-panel-open")).toBe("false");
    expect(Object.values(count).every((times) => times === 1)).toBe(true);
  });

  it("linha nova da leitura chega à célula", async () => {
    const { wrapper } = matrix();
    await wrapper.setProps({ rows: rows({ PAO: "Pão francês", BOLO: "Bolo", CHA: "Chá" }) });
    expect(wrapper.get('[data-cell="PAO@web"]').text()).toBe("Pão francês");
  });
});
