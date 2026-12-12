import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { contextFor, menuSelectsWithoutPending } from "./support/menuPending";

// Contrato da DEV-2026-1120 (#4990): a importação nomeada de um módulo local entra
// quando a função é declarada `async`; a que devolve Promise sem `async`/`await`
// fica fora, mesmo importada de módulo local. Este teste executa a varredura real,
// não só o texto da ficha.

describe("import local no item de menu (DEV-2026-1120)", () => {
  it("aceita o export async e recusa a função que só devolve Promise", () => {
    const raiz = mkdtempSync(join(tmpdir(), "menu-local-4990-"));
    try {
      mkdirSync(join(raiz, "app", "utils"), { recursive: true });
      writeFileSync(join(raiz, "app", "utils", "refresh.ts"), "export async function refresh() { await $fetch('/x'); }\n");
      writeFileSync(join(raiz, "app", "utils", "promise.ts"), "export const refreshPromise = () => $fetch('/x');\n");
      const arquivo = join(raiz, "app", "pages", "index.vue");
      const fonte = "<script setup>import { refresh } from '~/utils/refresh'; import { refreshPromise } from '~/utils/promise'; const items = [{ label: 'x', onSelect: () => void refresh() }, { label: 'y', onSelect: () => void refreshPromise() }]</script>";
      writeFileSync(arquivo, fonte);
      const contexto = contextFor(fonte, arquivo, raiz);
      expect([...(contexto.asyncNames ?? [])]).toContain("refresh");
      expect([...(contexto.asyncNames ?? [])]).not.toContain("refreshPromise");
      expect(menuSelectsWithoutPending(fonte, contexto)).toEqual(["refresh"]);
    } finally {
      rmSync(raiz, { recursive: true, force: true });
    }
  });
});
