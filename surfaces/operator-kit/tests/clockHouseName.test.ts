import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// O nome antigo (clock + HHMM) nasceu quando a função devolvia "HHMM"; em 16/11/2026
// ela passou a devolver a hora da casa ("15h50") no fuso da loja, delegando a
// `formatClock` (DEV-2026-026, #2510). O nome descrevia o formato antigo e ficou. A
// decisão do lote #2503 é trocar os chamadores por `formatClock(ms, STORE_TIME_ZONE)` e
// apagar a função, sem resíduo em `surfaces/`.

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../../..");
const THIS_FILE = relative(repo, fileURLToPath(import.meta.url));
const SKIP = new Set(["node_modules", ".nuxt", ".output", ".output-e2e", "dist", "coverage", ".data", ".git"]);
// Montado para o próprio teste não casar a busca.
const OLD_NAME = "clock" + "HHMM";

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (SKIP.has(name)) return [];
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|vue)$/.test(name) ? [path] : [];
  });
}

describe("a hora da casa não guarda o nome do formato antigo", () => {
  it("nenhum arquivo de surfaces/ cita o nome antigo", () => {
    const files = sources(join(repo, "surfaces")).filter((path) => relative(repo, path) !== THIS_FILE);
    const offenders = files.filter((path) => readFileSync(path, "utf8").includes(OLD_NAME)).map((path) => relative(repo, path));
    expect(offenders, "troque o chamador por formatClock(ms, STORE_TIME_ZONE)").toEqual([]);
  });

  it("courierProgress.ts formata a hora com formatClock e o fuso da loja", () => {
    const text = readFileSync(join(repo, "surfaces/operator-kit/app/presentation/courierProgress.ts"), "utf8");
    expect(text).toContain("formatClock(");
    expect(text).toContain("STORE_TIME_ZONE");
  });
});
