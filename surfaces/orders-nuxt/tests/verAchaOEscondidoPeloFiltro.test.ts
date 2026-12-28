// "Ver" no aviso, quando um filtro esconde o pedido (DEV-2026-1784). Quem só expede não abre o
// pedido, e o botão não fazia nada.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("os avisos do Gestor para quem só expede", () => {
  it("os três avisos passam por aqui para quem só expede", () => {
    const page = readFileSync(new URL("../app/pages/index.vue", import.meta.url), "utf8");
    for (const [from, to] of [
      ["async function seeAttention", "const notices ="],
      ["async function showPromiseRisk", "const stageLateCards"],
      ["async function showStageLate", "const promiseScreenAlert"],
    ]) {
      expect(page.slice(page.indexOf(from!), page.indexOf(to!)), from).toContain("await bringOnScreen(");
    }
  });
});
