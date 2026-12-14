import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { REPORT_HISTORY_COLUMNS } from "../app/presentation/reports";

// Os três textos cortados que a sonda da CI achou na Produção (#5147, itens 2, 3 e 4):
// o nome da ficha no cartão de Receitas, o nome do produto no ladrilho de Timers e a
// coluna "Ficha técnica" do Histórico dos Relatórios. A medida de verdade é a sonda no
// navegador da fila (`tests/e2e/clippedText.spec.ts`); este aceite confere, lendo
// arquivo, que cada conserto está na tela e que a entrada saiu da lista `KNOWN`, de modo
// que a sonda reprova se o corte voltar.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const read = (...path: string[]) => readFileSync(join(appDir, ...path), "utf8");

/** As classes do elemento que desenha `{{ expression }}` como texto próprio. */
function classesOf(source: string, expression: string): string[] {
  const escaped = expression.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`<(?:p|span)\\b[^>]*\\bclass="([^"]*)"[^>]*>\\{\\{\\s*${escaped}\\s*\\}\\}`).exec(source);
  expect(match, `o elemento de {{ ${expression} }} não foi achado`).not.toBeNull();
  return (match?.[1] ?? "").split(/\s+/);
}

const CUTS = ["truncate", "line-clamp-1", "text-ellipsis", "overflow-hidden", "whitespace-nowrap"];

describe("textos cortados da Produção (#5147)", () => {
  it("Receitas: o nome da ficha quebra em linhas, não corta", () => {
    const classes = classesOf(read("app", "pages", "recipes", "index.vue"), "entry.name");
    for (const cut of CUTS) expect(classes).not.toContain(cut);
    expect(classes).toContain("break-words");
  });

  it("Timers: o nome do produto no ladrilho quebra em linhas, não corta", () => {
    const classes = classesOf(read("app", "pages", "timers.vue"), "tag.label");
    for (const cut of CUTS) expect(classes).not.toContain(cut);
    expect(classes).toContain("break-words");
  });

  it("Relatórios: o cabeçalho 'Ficha técnica' do Histórico fica numa linha só", () => {
    const column = REPORT_HISTORY_COLUMNS.find((entry) => "accessorKey" in entry && entry.accessorKey === "recipe_name");
    expect(column?.header).toBe("Ficha técnica");
    const meta = (column && "meta" in column ? column.meta : undefined) as { class?: { th?: string } } | undefined;
    expect((meta?.class?.th ?? "").split(/\s+/)).toContain("whitespace-nowrap");
  });

  it("a sonda não declara mais nenhum dos três como corte conhecido", () => {
    const spec = read("tests", "e2e", "clippedText.spec.ts");
    const block = /const KNOWN: readonly KnownClippedText\[\] = \[([\s\S]*?)\];/.exec(spec);
    expect(block, "a lista KNOWN não foi achada").not.toBeNull();
    const entries = (block?.[1] ?? "").split("\n").filter((line) => line.trim().startsWith("{"));
    const fixed = entries.filter(
      (entry) =>
        /route: "\/recipes"/.test(entry) ||
        (/route: "\/timers"/.test(entry) && /Pain au chocolat/.test(entry)) ||
        (/route: "\/reports"/.test(entry) && /Ficha técnica/.test(entry)),
    );
    expect(fixed).toEqual([]);
  });
});
