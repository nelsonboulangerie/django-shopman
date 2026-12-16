import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { TAB_DRAFT_STORAGE_KEY } from "~/utils/tabDraft";

// A comanda local volta ao recarregar sem rede, na fila (#5061, sobra da #3319).
//
// O aceite de componente da #3319 prova o rascunho e a volta dele no `cart`; a jornada
// de navegador (rede cortada, comanda pela metade, recarregar, validar, recarregar de
// novo) mora em `tests/e2e/offline-shell.spec.ts`, no build de produção com o service
// worker. Este guarda confere, lendo arquivo, que ela está na suíte de navegador que o
// Surfaces Gate roda para o PDV na fila, que corta a rede de verdade, e que lê a fila e o
// rascunho nos mesmos lugares onde o app os grava: com outro nome, a conta da fila daria
// sempre vazia e a prova passaria sem provar.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SPEC = join(appDir, "tests", "e2e", "offline-shell.spec.ts");
const STORE = join(appDir, "app", "utils", "offlineSaleStore.ts");
const JOURNEY = "a comanda local em montagem volta ao recarregar sem rede, sem duplicar a fila";

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

/** O corpo do teste da jornada, do título até o próximo `test(`. */
function journeyBody(spec: string): string {
  const start = spec.indexOf(`test("${JOURNEY}"`);
  if (start < 0) return "";
  const next = spec.indexOf("\n  test(", start + 1);
  return spec.slice(start, next < 0 ? undefined : next);
}

describe("a comanda local volta ao recarregar sem rede, na fila", () => {
  it("o spec está na suíte de navegador que o Surfaces Gate roda para o PDV", () => {
    const contracts = JSON.parse(readFileSync(join(appDir, "..", "contracts.json"), "utf8")) as {
      surfaces: Record<string, { dir: string; capabilities?: Record<string, unknown> }>;
    };
    const pos = Object.values(contracts.surfaces).find((entry) => entry.dir === "pos-nuxt");
    expect(pos?.capabilities?.browser).toBe("test:e2e");
    const scripts = JSON.parse(readFileSync(join(appDir, "package.json"), "utf8")).scripts;
    expect(scripts["test:e2e"]).toBe("playwright test");
    const config = readFileSync(join(appDir, "playwright.config.ts"), "utf8");
    expect(config).toContain('testDir: "./tests/e2e"');
    expect(config).toContain('testMatch: "**/*.spec.ts"');
    expect(read(SPEC)).not.toMatch(/(test|describe)\.(skip|fixme|only|fail)\(/);
  });

  it("a jornada corta a rede, monta a comanda, recarrega, valida e recarrega de novo", () => {
    const body = journeyBody(read(SPEC));
    expect(body, `falta o teste "${JOURNEY}" em tests/e2e/offline-shell.spec.ts`).not.toBe("");
    expect(body).toContain("await primeShell(page);");
    expect(body).toContain("await context.setOffline(true);");
    // Dois recarregar sem rede: com a comanda pela metade e com a venda já validada.
    expect(body.match(/await page\.reload\(\);/g)?.length).toBe(2);
    expect(body.indexOf("setOffline(false)")).toBeGreaterThan(body.lastIndexOf("page.reload()"));
    expect(body).toContain('getByText("A comanda sem conexão voltou como você deixou.")).toBeVisible()');
  });

  it("confere a fila do IndexedDB e o rascunho nos lugares onde o app os grava", () => {
    const store = read(STORE);
    const dbName = /const DB_NAME = "([^"]+)";/.exec(store)?.[1];
    const storeName = /const STORE = "([^"]+)";/.exec(store)?.[1];
    expect(dbName, "DB_NAME não achado em utils/offlineSaleStore.ts").toBeTruthy();
    expect(storeName, "STORE não achado em utils/offlineSaleStore.ts").toBeTruthy();
    const spec = read(SPEC);
    expect(spec).toContain(`indexedDB.open("${dbName}")`);
    expect(spec).toContain(`.objectStore("${storeName}").getAll()`);
    expect(spec).toContain(`localStorage.getItem("${TAB_DRAFT_STORAGE_KEY}")`);

    const body = journeyBody(spec);
    // Montar não é vender; a venda validada é uma só depois do segundo recarregar e
    // é ela, com a mesma chave, que o servidor recebe na volta.
    expect(body).toContain("expect(await queuedSales(page)).toEqual([]);");
    expect(body).toContain("expect(await queuedSales(page)).toEqual([queued]);");
    expect(body).toContain("expect(await draftLines(page)).toBeNull();");
    expect(body).toContain("expect(sent.client_request_id).toBe(queued.id);");
    // O que foi lançado é o que se cobra: as linhas do rascunho, o total da fila e o
    // do fechamento; e o servidor recebe um fechamento só, com a fila vazia depois.
    expect(body).toContain('toEqual([["CROISSANT", 2], ["PAIN-CHOC", 1]]);');
    expect(body).toContain("expect(queued.totalQ).toBe(3590);");
    expect(body).toContain("expect(sent.expected_total_q).toBe(3590);");
    expect(body).toContain("expect(closes.length).toBe(before + 1);");
    expect(body).toContain("await expect.poll(() => queuedSales(page)).toEqual([]);");
  });
});
