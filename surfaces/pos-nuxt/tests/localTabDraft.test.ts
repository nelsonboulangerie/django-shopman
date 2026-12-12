// O mecanismo do rascunho da comanda local (#3319), na unidade do `utils/tabDraft`:
// grava, volta, expira e devolve a falha de storage. O comportamento da tela
// (restaurar no `cart` sem chamar o servidor) fica no teste de componente
// `composables/usePosSale.localTabDraft.test.ts`.
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { readTabDraft, writeTabDraft, TAB_DRAFT_MAX_AGE_MS } from "~/utils/tabDraft";

const fields = { items: [{ sku: "PAO", name: "Pão", qty: 1 }] };

function localDraft(overrides: Record<string, unknown> = {}) {
  return {
    tabRef: "15",
    tabDisplay: "15",
    tabSessionKey: "",
    localTab: true,
    baseItemsKey: "[]",
    operatorId: "7",
    savedAt: new Date().toISOString(),
    fields,
    ...overrides,
  };
}

let realStorage: Storage;

beforeEach(() => {
  realStorage = globalThis.localStorage;
  const stored = new Map<string, string>();
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => stored.set(key, value),
      removeItem: (key: string) => stored.delete(key),
    },
  });
});

afterEach(() => {
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: realStorage });
});

describe("utils/tabDraft: a comanda local no dispositivo", () => {
  it("grava e devolve a comanda local sem sessão de servidor", () => {
    expect(writeTabDraft(localDraft())).toBe(true);

    const back = readTabDraft();
    expect(back).not.toBeNull();
    expect(back?.localTab).toBe(true);
    expect(back?.tabRef).toBe("15");
    expect(back?.fields.items).toEqual(fields.items);
  });

  it("não devolve um rascunho mais velho que a janela do turno", () => {
    expect(writeTabDraft(localDraft({ savedAt: new Date(Date.now() - TAB_DRAFT_MAX_AGE_MS - 1).toISOString() }))).toBe(true);

    expect(readTabDraft()).toBeNull();
  });

  it("diz que não persistiu quando o storage falha", () => {
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: {
        getItem: () => null,
        setItem: () => {
          throw new Error("storage cheio");
        },
        removeItem: () => {},
      },
    });

    expect(writeTabDraft(localDraft())).toBe(false);
  });
});
