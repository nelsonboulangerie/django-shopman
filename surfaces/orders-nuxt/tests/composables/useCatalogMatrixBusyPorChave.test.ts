import { effect } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useCatalogMatrix } from "../../app/composables/useCatalogMatrix";

// Aceite da DEV-2026-1185 (#5149). A sonda de clique mediu 200 a 215 ms de script em cada
// toque no painel do produto do Catálogo: o "ocupado" era um Set trocado inteiro a cada
// gesto, então quem perguntava por QUALQUER chave (as 50 linhas da matriz) reexecutava
// quando UMA chave mudava. Aqui: quem lê uma chave só reexecuta quando ela muda.

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({
  data: { value: { operator: { id: 1 } } },
}));

const action = {
  ref: "edit-cell",
  enabled: true,
  reason: "",
  method: "POST",
  payload_schema: {
    base_revision: "base",
    base_revisions: { price_q: "price", is_sellable: "sellable" },
    expected_actor_id: 1,
    ref: "cell-ref",
  },
} as any;

/** Conta quantas vezes um leitor de `isBusy(chave)` roda (o render de uma célula). */
function reader(isBusy: (key: string) => boolean, key: string) {
  const seen: boolean[] = [];
  effect(() => {
    seen.push(isBusy(key));
  });
  return seen;
}

describe("ocupado do Catálogo é por chave", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = {
      matrix: {
        rows: [
          { sku: "PAO", cells: [{ surface_ref: "web", action }] },
          { sku: "BOLO", cells: [{ surface_ref: "web", action }] },
        ],
      },
    };
  });

  it("pausar um canal reexecuta só quem lê aquela célula", async () => {
    let release: (value: unknown) => void = () => {};
    env.fetchMock.mockReturnValue(new Promise((resolve) => (release = resolve)));
    const m = useCatalogMatrix();
    const touched = reader(m.isBusy, m.cellKey("PAO", "web"));
    const others = [
      reader(m.isBusy, m.cellKey("BOLO", "web")),
      reader(m.isBusy, m.cellKey("PAO", "ifood")),
      reader(m.isBusy, m.productKey("PAO")),
    ];

    const pausing = m.setCell("PAO", "web", { is_sellable: false });
    expect(touched).toEqual([false, true]);
    for (const other of others) expect(other).toEqual([false]);

    release({ outcome: "applied" });
    expect(await pausing).toBe(true);
    expect(touched).toEqual([false, true, false]);
    for (const other of others) expect(other).toEqual([false]);
  });

  it("pedir uma sugestão de IA não reexecuta nenhuma célula da matriz", async () => {
    let release: (value: unknown) => void = () => {};
    env.fetchMock.mockReturnValue(new Promise((resolve) => (release = resolve)));
    const m = useCatalogMatrix();
    const cells = ["PAO", "BOLO"].map((sku) => reader(m.isBusy, m.cellKey(sku, "web")));
    const field = reader(m.isBusy, m.aiAssistKey("PAO", "short_description"));

    const asking = m.aiAssist("PAO", "short_description", "");
    expect(field).toEqual([false, true]);
    release({ suggestion: "Pão da casa" });
    expect(await asking).toBe("Pão da casa");
    expect(field).toEqual([false, true, false]);
    for (const cell of cells) expect(cell).toEqual([false]);
  });
});
