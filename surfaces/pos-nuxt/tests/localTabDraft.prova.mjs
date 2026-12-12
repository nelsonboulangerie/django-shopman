// Prova executável do rascunho da comanda local (#3319), sem Nuxt nem vitest:
// roda com `node surfaces/pos-nuxt/tests/localTabDraft.prova.mjs`. O aceite de
// comportamento é o `usePosSale.localTabDraft.test.ts`; esta prova exercita o
// mecanismo de dispositivo que o aceite usa.
import assert from "node:assert/strict";

import { readTabDraft, writeTabDraft, TAB_DRAFT_MAX_AGE_MS } from "../app/utils/tabDraft.ts";

const fields = { items: [{ sku: "PAO", name: "Pão", qty: 1 }] };
const stored = new Map();
globalThis.localStorage = {
  getItem: (key) => stored.get(key) ?? null,
  setItem: (key, value) => stored.set(key, value),
  removeItem: (key) => stored.delete(key),
};

const localDraft = {
  tabRef: "15",
  tabDisplay: "15",
  tabSessionKey: "",
  localTab: true,
  baseItemsKey: "[]",
  operatorId: "7",
  savedAt: new Date().toISOString(),
  fields,
};

assert.equal(writeTabDraft(localDraft), true);
const back = readTabDraft();
assert.ok(back);
assert.equal(back.localTab, true);
assert.equal(back.tabRef, "15");
assert.equal(back.tabDisplay, "15");
assert.deepEqual(back.fields.items, fields.items);

// Mais velho que a janela do turno não volta sozinho.
assert.equal(writeTabDraft({ ...localDraft, savedAt: new Date(Date.now() - TAB_DRAFT_MAX_AGE_MS - 1).toISOString() }), true);
assert.equal(readTabDraft(), null);

// A comanda do servidor (#3315) continua aceita no mesmo formato.
assert.equal(writeTabDraft({ ...localDraft, localTab: undefined, tabSessionKey: "sess-1" }), true);
assert.equal(readTabDraft()?.tabSessionKey, "sess-1");

// Sem storage, a gravação diz que NÃO persistiu; a comanda local depende disso
// para avisar antes de um recarregar.
globalThis.localStorage = {
  getItem: () => null,
  setItem: () => {
    throw new Error("storage cheio");
  },
  removeItem: () => {},
};
assert.equal(writeTabDraft(localDraft), false);

console.log("rascunho local: ok");
