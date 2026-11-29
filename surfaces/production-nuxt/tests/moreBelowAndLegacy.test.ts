// WP-F21 (P2-21): o app usa o "Tem mais abaixo" do kit como o resto da suíte, não lê
// chave antiga do navegador (pré go-live não há legado) e não fixa fundo branco em
// diálogo (o tema decide). Trava por leitura dos fontes, como as do vocabulário.
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const read = (path: string) => readFileSync(join(ROOT, path), "utf8");

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "generated" ? [] : walk(full);
    return /\.(vue|ts)$/.test(entry.name) ? [full] : [];
  });
}
const APP = walk(join(ROOT, "app"));

describe("Tem mais abaixo (WP-F21)", () => {
  it.each([
    "app/pages/timers.vue",
    "app/pages/quality.vue",
    "app/pages/mise-en-place.vue",
    "app/pages/reports.vue",
    "app/pages/recipes/index.vue",
    "app/components/ProductionStageGrid.vue",
  ])("%s termina o conteúdo com <MoreBelow />", (path) => {
    expect(read(path)).toContain("<MoreBelow />");
  });
});

describe("sem legado no navegador e sem fundo branco fixo (P2-21)", () => {
  it("nenhum fonte lê chave antiga do localStorage", () => {
    const hits = APP.filter((file) => /LEGACY_STORAGE|["'`]fournil\.[a-z]|oven-timers/.test(readFileSync(file, "utf8")));
    expect(hits.map((file) => relative(ROOT, file))).toEqual([]);
  });

  it("bg-white só na prévia da etiqueta, que imita o papel", () => {
    const hits = APP.filter((file) => readFileSync(file, "utf8").includes("bg-white")).map((file) =>
      relative(ROOT, file),
    );
    expect(hits).toEqual([join("app", "components", "ProductionLabelPrintDialog.vue")]);
  });
});
