import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { contextFor, menuSelectsWithoutPending } from "./support/menuPending";

// Contrato da DEV-2026-1120 (#4990): a importação nomeada de um módulo local entra
// só quando a função é declarada `async`; a que devolve Promise sem `async`/`await`
// fica fora, mesmo importada de módulo local. Este teste executa a varredura real e
// prende o texto que o executor lê; no main de antes, o texto ainda dá dois
// resultados e o aceite vermelho-verde falha por AssertionError.

describe("import local no item de menu (DEV-2026-1120)", () => {
  it("aceita o export async, recusa a Promise sem async e prende a ficha", () => {
    const caminhoFicha = "../../docs/frentes/DEV-2026-1120.md";
    expect(existsSync(caminhoFicha)).toBe(true);
    const prosa = readFileSync(caminhoFicha, "utf8").replace(/\s+/g, " ");
    expect(prosa).toMatch(
      /importação nomeada de um módulo local[^.]*?(só|exclusivamente|apenas|somente)[^.]*?`async`/,
    );
    expect(prosa).toContain("mesmo importada de módulo local");

    const raiz = mkdtempSync(join(tmpdir(), "menu-local-4990-"));
    try {
      mkdirSync(join(raiz, "app", "utils"), { recursive: true });
      mkdirSync(join(raiz, "app", "pages"), { recursive: true });
      writeFileSync(join(raiz, "app", "utils", "refresh.ts"), "export async function refresh() { await $fetch('/x'); }\n");
      writeFileSync(join(raiz, "app", "utils", "constAsync.ts"), "export const refreshConst = async () => { await $fetch('/x'); };\n");
      writeFileSync(join(raiz, "app", "utils", "letAsync.ts"), "export let refreshLet = async () => { await $fetch('/x'); };\n");
      writeFileSync(join(raiz, "app", "utils", "varAsync.ts"), "export var refreshVar = async () => { await $fetch('/x'); };\n");
      writeFileSync(join(raiz, "app", "utils", "promise.ts"), "export const refreshPromise = () => $fetch('/x');\n");
      const arquivo = join(raiz, "app", "pages", "index.vue");
      const fonte = "<script setup>import { refresh } from '~/utils/refresh'; import { refreshConst } from '~/utils/constAsync'; import { refreshLet } from '~/utils/letAsync'; import { refreshVar } from '~/utils/varAsync'; import { refreshPromise } from '~/utils/promise'; const items = [{ label: 'x', onSelect: () => void refresh() }, { label: 'y', onSelect: () => void refreshConst() }, { label: 'w', onSelect: () => void refreshLet() }, { label: 'v', onSelect: () => void refreshVar() }, { label: 'z', onSelect: () => void refreshPromise() }]</script>";
      writeFileSync(arquivo, fonte);
      const contexto = contextFor(fonte, arquivo, raiz);
      for (const nome of ["refresh", "refreshConst", "refreshLet", "refreshVar"]) {
        expect([...(contexto.asyncNames ?? [])]).toContain(nome);
      }
      expect([...(contexto.asyncNames ?? [])]).not.toContain("refreshPromise");
      expect(menuSelectsWithoutPending(fonte, contexto)).toEqual([
        "refresh",
        "refreshConst",
        "refreshLet",
        "refreshVar",
      ]);
    } finally {
      rmSync(raiz, { recursive: true, force: true });
    }
  });
});
