import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compileScript, compileTemplate, parse } from "@vue/compiler-sfc";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1185 (#5149) e da DEV-2026-1197 (#3628), na página de verdade.
//
// #5149: a sonda de clique mediu 200 a 215 ms de script em cada toque no painel do
// produto, porque a página redesenhava a matriz inteira. A tabela mora numa fronteira de
// render (`CatalogMatrixFrame`), e ela só vale com slot ESTÁVEL: o Vue marca o slot como
// dinâmico (e refaz o filho a cada render do pai) quando o conteúdo usa uma variável de
// fora (`tableRow`, `surface`).
//
// #3628: a tabela entrega cada célula por slot de nome calculado, e o Vue patcheia o que
// vem desse slot sem otimização. Nesse caminho, componente com slot é redesenhado à
// força a cada render da tabela; componente sem slot, só quando as props mudam. Com a
// célula de slot, marcar uma linha a 375 px redesenhava as 1.310 células da matriz
// (sonda de clique, run 49416158086). Aqui o template da página é compilado como no
// build e o sinal de cada fronteira é lido do código gerado.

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
    const call = `_create(VNode|Block)\\((_component_${component}\\b|\\$setup\\["${component}"\\])`;
    if (!new RegExp(call).test(line)) return;
    const indent = line.match(/^\s*/)![0].length;
    const flag = lines
      .slice(index + 1)
      .map((next) => next.match(/^(\s*)_: (\d)/))
      .find((match) => match && match[1]!.length === indent + 2);
    flags.push(flag ? Number(flag[2]) : -1);
  });
  return flags;
}

/** Os slots de célula (`*-cell`) que a página entrega ao `OperatorTable`, com o que
 *  cada um desenha: componente ou não, e quantos filhos (o slot dele) leva. */
function cellSlots() {
  const { descriptor } = parse(source, { filename: page });
  type Node = {
    type: number;
    tag?: string;
    tagType?: number;
    children?: Node[];
    props?: { type: number; name: string; arg?: { content: string } }[];
  };
  const find = (node: Node): Node | undefined =>
    node.tag === "OperatorTable" ? node : node.children?.map(find).find(Boolean);
  const table = find(descriptor.template!.ast as unknown as Node)!;
  const ELEMENT = 1;
  const COMPONENT = 1;
  const visible = (nodes: Node[] = []) => nodes.filter((node) => node.type === ELEMENT);
  return visible(table.children).flatMap((child) => {
    const slot = child.props?.find((prop) => prop.name === "slot")?.arg?.content ?? "";
    if (!slot.endsWith("-cell") && !slot.endsWith("-cell`")) return [];
    return [
      {
        slot,
        drawn: visible(child.children).map((node) => ({
          component: node.tagType === COMPONENT,
          children: visible(node.children).length,
        })),
      },
    ];
  });
}

describe("a matriz do Catálogo não é redesenhada pelo toque no painel do produto", () => {
  it("a tabela mora numa fronteira de render com slot estável", () => {
    expect(slotFlags("CatalogMatrixFrame")).toEqual([STABLE]);
  });

  it("cada célula da tabela é um componente sem slot, com a linha como prop", () => {
    const cells = cellSlots();
    expect(cells.map((cell) => cell.slot)).toEqual([
      "product-cell",
      "actions-cell",
      "`${surfaceColumnId(surface.ref)}-cell`",
    ]);
    for (const cell of cells) {
      expect(cell.drawn, cell.slot).toEqual([{ component: true, children: 0 }]);
    }
  });

  it("o conteúdo das células é escrito fora da tabela, com slot estável", () => {
    for (const define of ["DefineProductCell", "DefineActionsCell", "DefineSurfaceCell"]) {
      expect(slotFlags(define), define).toEqual([STABLE]);
    }
  });

  // #3628: "abrindo" era `detailLoading && detailSku === row.sku`, lido por toda célula
  // de produto. Abrir um produto redesenhava as 131 (sonda de clique, run 49416158086).
  it("o nome que abre o produto pergunta só pela própria linha", () => {
    const button = source.match(/<NuxtButton[^>]*data-catalog-open[^>]*>/)?.[0] ?? "";
    expect(button).toContain(':loading="openingRow.has(row.sku)"');
    expect(button).not.toMatch(/detailLoading|detailSku/);
    expect(source).toContain("const openingRow = reactive(new Set<string>());");
  });

  it("fechar o painel não desmonta o produto que ele mostra", () => {
    const close = source.match(/function closeDetail\(\) \{([\s\S]*?)\n\}/)?.[1] ?? "";
    expect(close).toContain("detailSku.value = null");
    expect(close).not.toMatch(/\bdetail\.value\s*=/);
  });
});
