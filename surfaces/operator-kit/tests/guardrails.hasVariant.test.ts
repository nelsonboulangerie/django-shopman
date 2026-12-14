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

type Variant = { file: string; name: string; selector: string };

/** O mesmo texto, com o miolo de cada string trocado por `_`: chave, parêntese, vírgula e
 *  `:has(` de dentro de aspas não são estrutura. Os índices ficam iguais aos do original. */
function masked(source: string): string {
  return source.replace(/(["'])(?:\\.|(?!\1)[^\\])*\1/g, (text) => text[0] + "_".repeat(text.length - 2) + text[0]);
}

/** O índice do fecho que casa com a abertura em `open` (parêntese ou chave); -1 se não fecha. */
function closeOf(structure: string, open: number): number {
  const [opening, closing] = structure[open] === "(" ? ["(", ")"] : ["{", "}"];
  let depth = 0;
  for (let index = open; index < structure.length; index += 1) {
    if (structure[index] === opening) depth += 1;
    else if (structure[index] === closing && (depth -= 1) === 0) return index;
  }
  return -1;
}

/** Os seletores de cada `@custom-variant` de um CSS, nas duas formas do Tailwind 4: a de uma
 *  linha, `nome (seletor);`, e a de bloco, `nome { seletor { @slot; } }`. No bloco, seletor é o
 *  que abre cada chave e não é regra-arroba. Forma que a trava não lê (sem parêntese nem
 *  chave, ou sem fecho) volta com seletor "", e a trava reprova. */
export function variantsOf(source: string, file = ""): Variant[] {
  const structure = masked(source);
  return [...structure.matchAll(/@custom-variant\s+([\w-]+)\s*/g)].flatMap((match) => {
    const name = match[1]!;
    const open = match.index + match[0].length;
    const close = "({".includes(structure[open] ?? "?") ? closeOf(structure, open) : -1;
    if (close < 0) return [{ file, name, selector: "" }];
    if (structure[open] === "(") return [{ file, name, selector: source.slice(open + 1, close).trim() }];
    // Bloco só de regra-arroba (`rail`, `norail`) não tem seletor: lido, e nada a reprovar.
    return [...structure.slice(open + 1, close).matchAll(/([^{};]+)\{/g)]
      .map((rule) => source.slice(open + 1 + rule.index, open + 1 + rule.index + rule[1]!.length).trim())
      .filter((selector) => !selector.startsWith("@"))
      .map((selector) => ({ file, name, selector }));
  });
}

/** Cada `@custom-variant` dos CSS do kit. */
function variants(): Variant[] {
  return readdirSync(css)
    .filter((file) => file.endsWith(".css"))
    .flatMap((file) => variantsOf(readFileSync(join(css, file), "utf8").replace(/\/\*[\s\S]*?\*\//g, ""), file));
}

/** As alternativas do seletor: a vírgula só separa fora de parênteses. */
function alternatives(text: string): string[] {
  const selector = masked(text);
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
  it("a trava lê toda variante do kit, de uma linha ou de bloco", () => {
    expect(variants().map((variant) => variant.name)).toContain("suite-page");
    expect(variants().filter((variant) => !variant.selector).map((variant) => `${variant.file}: ${variant.name}`)).toEqual([]);
    const block = variantsOf("@custom-variant bypass {\n  &:where(:root:has([data-bypass]) *) { @slot; }\n}\n");
    expect(block).toEqual([{ file: "", name: "bypass", selector: "&:where(:root:has([data-bypass]) *)" }]);
    expect(block.every((variant) => hasAfterSubject(variant.selector))).toBe(true);
    const nested = variantsOf("@custom-variant any-hover {\n  @media (any-hover: hover) {\n    &:hover, &:has(.x) { @slot; }\n  }\n}");
    expect(nested.map((variant) => variant.selector)).toEqual(["&:hover, &:has(.x)"]);
    expect(variantsOf("@custom-variant solta;")).toEqual([{ file: "", name: "solta", selector: "" }]);
    expect(variantsOf("@custom-variant aberta {\n  &:has(.x) { @slot; }\n")).toEqual([{ file: "", name: "aberta", selector: "" }]);
    // Chave e `:has(` dentro de aspas são texto do atributo, não estrutura.
    const quoted = variantsOf('@custom-variant bypass { [data-x="}"] &:has(.x) { @slot; } }');
    expect(quoted).toEqual([{ file: "", name: "bypass", selector: '[data-x="}"] &:has(.x)' }]);
    expect(hasAfterSubject(quoted[0]!.selector)).toBe(true);
    expect(hasAfterSubject('&[data-x=":has(.x)"]')).toBe(false);
    expect(variantsOf("@custom-variant rail {\n  @media (min-width: 768px) { @slot; }\n}")).toEqual([]);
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
