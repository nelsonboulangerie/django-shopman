import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { isGeneratedDir } from "./support/generatedDirs";

// Guardrail de PROPRIEDADE (DEV-2026-1555, #5741): o que a tela já anunciou ao
// operador mora UMA vez, em `operator-kit/app/utils/announcedFacts.ts`. O Gestor
// tinha a cópia própria da mesma regra (`gestor_seen_<dia>`), e a cópia que
// envelhece sozinha é a que volta a tocar o aviso a cada recarga. Nenhuma
// superfície escreve a chave `<escopo>_seen_<dia>` por conta própria.

const surfacesDir = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const OWNER = join(surfacesDir, "operator-kit", "app", "utils", "announcedFacts.ts");
const SEEN_KEY = /_seen_/;

function sourceFiles(dir: string, found: string[] = []): string[] {
  if (!existsSync(dir)) return found;
  for (const entry of readdirSync(dir)) {
    if (isGeneratedDir(entry)) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) sourceFiles(full, found);
    else if (full.endsWith(".ts") || full.endsWith(".vue")) found.push(full);
  }
  return found;
}

describe("nenhuma superfície guarda 'anunciado' fora do announcedFacts", () => {
  it("só o announcedFacts escreve a chave `<escopo>_seen_<dia>`", () => {
    const offenders = readdirSync(surfacesDir)
      .map((name) => join(surfacesDir, name))
      .filter((dir) => statSync(dir).isDirectory())
      .flatMap((dir) => sourceFiles(join(dir, "app")))
      .filter((file) => file !== OWNER && SEEN_KEY.test(readFileSync(file, "utf8")))
      .map((file) => file.slice(surfacesDir.length + 1));
    expect(offenders).toEqual([]);
  });
});
