import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// DEV-2026-1190 (achado da #5149). A variante `suite-page:` era `&:where(:root:has(…) *)`: o
// `:has()` dentro do composto do PRÓPRIO elemento. O navegador não consegue saber quem
// depende dele e recalcula o estilo do documento inteiro a cada nó que entra ou sai
// (65 ms por toque no Catálogo do Gestor, 10 mil nós, medido pela sonda de clique em
// 14/12/2026; reescrita com o `:has()` no ancestral, o mesmo toque recalcula 20 nós).
// Variante com `:has()` põe a condição no ancestral: `:where(<quem tem>) &`.

const css = resolve(dirname(fileURLToPath(import.meta.url)), "../app/assets/css");

/** Cada `@custom-variant nome (seletor);` de uma linha, nos CSS do kit. */
function variants(): { file: string; name: string; selector: string }[] {
  return readdirSync(css)
    .filter((file) => file.endsWith(".css"))
    .flatMap((file) =>
      [...readFileSync(join(css, file), "utf8").matchAll(/^@custom-variant\s+([\w-]+)\s+\((.+)\);\s*$/gm)].map(
        (match) => ({ file, name: match[1]!, selector: match[2]! }),
      ),
    );
}

/** As alternativas do seletor: a vírgula só separa fora de parênteses. */
function alternatives(selector: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let start = 0;
  [...selector].forEach((char, index) => {
    if (char === "(") depth += 1;
    else if (char === ")") depth -= 1;
    else if (char === "," && depth === 0) {
      parts.push(selector.slice(start, index));
      start = index + 1;
    }
  });
  return [...parts, selector.slice(start)];
}

/** `:has()` depois do `&`, na mesma alternativa: a condição ficou no composto do elemento. */
function hasAfterSubject(selector: string): boolean {
  return alternatives(selector).some((part) => part.includes("&") && part.slice(part.indexOf("&")).includes(":has("));
}

describe("variante com :has() não recalcula o documento inteiro", () => {
  it("o kit declara variantes de uma linha (a trava lê alguma coisa)", () => {
    expect(variants().map((variant) => variant.name)).toContain("suite-page");
  });

  it("nenhuma variante põe :has() depois do & (no composto do próprio elemento)", () => {
    const offenders = variants()
      .filter((variant) => hasAfterSubject(variant.selector))
      .map((variant) => `${variant.file}: ${variant.name} (${variant.selector})`);
    expect(offenders).toEqual([]);
  });

  it("a trava lê a vírgula de dentro do parêntese como parte da mesma alternativa", () => {
    for (const selector of [
      '&:where(:root:has([data-suite="v3"]) *)',
      "&:where(.eligible, :has(.marker))",
      "&:is(.a, .b):has(.marker)",
      ".plain &, &:has(.marker)",
    ]) {
      expect(hasAfterSubject(selector), selector).toBe(true);
    }
    for (const selector of [
      ':where(:root:has([data-suite="v3"], [data-operator-catalog])) &',
      ":where(.wrap:has(.marker)) &, &:where(.plain)",
      "&:where(.a, .b)",
    ]) {
      expect(hasAfterSubject(selector), selector).toBe(false);
    }
  });

  it("suite-page casa pela página: a raiz que tem o marcador, em qualquer descendente", () => {
    const suitePage = variants().find((variant) => variant.name === "suite-page");
    expect(suitePage?.selector).toBe(':where(:root:has([data-suite="v3"], [data-operator-catalog])) &');
  });
});
