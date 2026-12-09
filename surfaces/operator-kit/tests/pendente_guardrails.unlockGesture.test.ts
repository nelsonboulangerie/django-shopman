import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { isGeneratedDir } from "./support/generatedDirs";

// Guardrail do GESTO DE DESBLOQUEAR COM O PIN (#3407, DEV-2026-278). Quem vai operar
// toca no próprio nome na tela de bloqueio e digita o PIN no teclado da tela; o gesto
// mora no kit (`tests/support/operatorGestures.ts`, `operatorUnlocksWithPin`), que serve
// ao PIN de 4 fixos (o quarto dígito já entra) e ao antigo (confirma só se a tela pedir).
//
// Quando o gesto do kit ainda esperava o Confirmar, a Produção (WP-F00, #3406) e o PDV
// ao vivo (J-P5) ganharam cópias próprias, e a J-P4 do Gestor passou a importar a da
// Produção. Cópia de gesto diverge em silêncio: a jornada mede o gesto local, não o da
// casa. Esta trava diz que só o kit desbloqueia.
//
// Varre os arquivos de Playwright (`*.spec.ts`, e tudo dentro de `support/`) das pastas
// `tests/` das superfícies, fora do próprio kit e de pasta gerada.

const surfacesDir = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const KIT_GESTURES = "operator-kit/tests/support/operatorGestures";

function walk(dir: string, out: string[]): string[] {
  for (const entry of readdirSync(dir)) {
    if (isGeneratedDir(entry)) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (full.endsWith(".ts")) out.push(full);
  }
  return out;
}

function playwrightFiles(): Map<string, string> {
  const files = new Map<string, string>();
  for (const surface of readdirSync(surfacesDir)) {
    if (surface === "operator-kit" || isGeneratedDir(surface)) continue;
    const testsDir = join(surfacesDir, surface, "tests");
    try {
      if (!statSync(testsDir).isDirectory()) continue;
    } catch {
      continue;
    }
    for (const full of walk(testsDir, [])) {
      const rel = relative(surfacesDir, full).split("\\").join("/");
      if (rel.endsWith(".spec.ts") || rel.includes("/support/")) files.set(rel, readFileSync(full, "utf8"));
    }
  }
  return files;
}

/** O nome local do `operatorUnlocksWithPin` importado do kit (com alias ou sem), ou null. */
function kitUnlockImport(source: string, from: RegExp): string | null {
  const importRe = /import\s*\{([^}]*)\}\s*from\s*["']([^"']+)["']/g;
  for (const match of source.matchAll(importRe)) {
    if (!from.test(match[2]!)) continue;
    for (const spec of match[1]!.split(",")) {
      const named = spec.trim().match(/^operatorUnlocksWithPin(?:\s+as\s+(\w+))?$/);
      if (named) return named[1] ?? "operatorUnlocksWithPin";
    }
  }
  return null;
}

const fromKit = new RegExp(`${KIT_GESTURES.replace(/\//g, "\\/")}(\\.ts)?$`);

/** As funções de desbloqueio com PIN declaradas no arquivo, com o corpo de cada uma. */
function unlockFunctions(source: string): { name: string; body: string }[] {
  const found: { name: string; body: string }[] = [];
  const declRe = /(?:^|\n)(?:export\s+)?(?:async\s+function\s+|function\s+|(?:const|let)\s+)(\w+)/g;
  for (const match of source.matchAll(declRe)) {
    const name = match[1]!;
    if (!/unlock\w*pin/i.test(name)) continue;
    const start = match.index! + match[0].length;
    const end = source.slice(start).search(/\n\}/);
    found.push({ name, body: end < 0 ? source.slice(start) : source.slice(start, start + end) });
  }
  return found;
}

const files = playwrightFiles();

describe("só o kit desbloqueia com o PIN", () => {
  it("a varredura acha os arquivos das jornadas que desbloqueiam", () => {
    for (const floor of ["production-nuxt/tests/operator/support/", "pos-nuxt/tests/e2e-live/support/", "orders-nuxt/tests/operator/"]) {
      expect([...files.keys()].some((rel) => rel.startsWith(floor)), floor).toBe(true);
    }
  });

  it("nenhum arquivo fora do kit toca o nome na tela de bloqueio", () => {
    const offenders = [...files].filter(([, source]) => source.includes("Quem está operando?")).map(([rel]) => rel);
    expect(offenders).toEqual([]);
  });

  it("toda função de desbloqueio fora do kit chama o gesto do kit", () => {
    const offenders: string[] = [];
    for (const [rel, source] of files) {
      const fns = unlockFunctions(source);
      if (!fns.length) continue;
      const local = kitUnlockImport(source, fromKit);
      for (const fn of fns) {
        if (!local || !new RegExp(`\\b${local}\\s*\\(`).test(fn.body)) offenders.push(`${rel}: ${fn.name}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("as três jornadas usam o gesto do kit", () => {
    const production = files.get("production-nuxt/tests/operator/support/operator.ts") ?? "";
    expect(production).toMatch(
      /export\s*\{[^}]*\boperatorUnlocksWithPin\b[^}]*\}\s*from\s*["'][^"']*operator-kit\/tests\/support\/operatorGestures["']/,
    );

    const jp4 = files.get("orders-nuxt/tests/operator/jp4-rendeu-menos-que-o-encomendado.spec.ts") ?? "";
    const jp4Local = kitUnlockImport(jp4, fromKit);
    expect(jp4Local).not.toBeNull();
    expect(jp4).toMatch(new RegExp(`\\b${jp4Local}\\s*\\(`));

    const jp5 = files.get("pos-nuxt/tests/e2e-live/jp5-pedido-a-producao.live.spec.ts") ?? "";
    expect(kitUnlockImport(jp5, /^\.\/support\/operator$/)).toBe("operatorUnlocksWithPin");
    expect(jp5).toMatch(/\boperatorUnlocksWithPin\s*\(/);
  });
});
