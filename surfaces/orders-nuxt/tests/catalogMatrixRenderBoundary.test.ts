import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compileScript, compileTemplate, parse } from "@vue/compiler-sfc";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1185 (#5149), na página de verdade. A sonda de clique mediu 200 a
// 215 ms de script em cada toque no painel do produto: a página redesenhava a matriz
// inteira, porque os slots de nome calculado obrigam o Vue a refazer a tabela a cada
// render da página, e o conteúdo de cada célula rodava no render da tabela.
//
// O conserto são duas fronteiras de render (`CatalogMatrixFrame` em volta da tabela,
// `CatalogMatrixCell` em cada célula), e elas só valem com slot ESTÁVEL: o Vue marca o
// slot como dinâmico (e refaz o filho a cada render do pai) quando o conteúdo usa uma
// variável do slot de fora (`tableRow`, `surface`). Aqui o template da página é
// compilado como no build e o sinal de cada fronteira é lido do código gerado.

const page = resolve(dirname(fileURLToPath(import.meta.url)), "../app/pages/catalog.vue");
const source = readFileSync(page, "utf8");

const STABLE = 1;

/** O sinal (`_:`) do objeto de slots de cada uso de `component` no render compilado. */
function slotFlags(component: string): number[] {
  const { descriptor } = parse(source, { filename: page });
  const { bindings } = compileScript(descriptor, { id: "catalog" });
  const { code } = compileTemplate({
    source: descriptor.template!.content,
    filename: page,
    id: "catalog",
    compilerOptions: { prefixIdentifiers: true, bindingMetadata: bindings },
  });
  const lines = code.split("\n");
  const flags: number[] = [];
  lines.forEach((line, index) => {
    if (!new RegExp(`_create(VNode|Block)\\(_component_${component}\\b`).test(line)) return;
    const indent = line.match(/^\s*/)![0].length;
    const flag = lines
      .slice(index + 1)
      .map((next) => next.match(/^(\s*)_: (\d)/))
      .find((match) => match && match[1]!.length === indent + 2);
    flags.push(flag ? Number(flag[2]) : -1);
  });
  return flags;
}

describe("a matriz do Catálogo não é redesenhada pelo toque no painel do produto", () => {
  it("a tabela mora numa fronteira de render com slot estável", () => {
    expect(slotFlags("CatalogMatrixFrame")).toEqual([STABLE]);
  });

  it("a célula do produto, a do menu da linha e a de cada canal têm render próprio, com slot estável", () => {
    expect(slotFlags("CatalogMatrixCell")).toEqual([STABLE, STABLE, STABLE]);
  });

  it("fechar o painel não desmonta o produto que ele mostra", () => {
    const close = source.match(/function closeDetail\(\) \{([\s\S]*?)\n\}/)?.[1] ?? "";
    expect(close).toContain("detailSku.value = null");
    expect(close).not.toMatch(/\bdetail\.value\s*=/);
  });
});
