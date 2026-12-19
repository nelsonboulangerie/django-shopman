import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { describe, expect, it } from "vitest";

// O BLOCO QUE SE REPETE NA GEOMETRIA DO PDV NÃO REPETE UM GESTO SEM OLHAR A TELA (#5542).
//
// Em 19/12 a fila derrubou o #5537 três vezes no Surfaces Gate: o preparo que abre a comanda
// (`click` e espera da venda dentro de `expect(...).toPass`) clicou no fim do prazo, a venda
// abriu, o `click` estourou esperando a navegação, e as tentativas seguintes procuraram na
// venda o botão que só existe na grade, até os 110 s. Um gesto dentro do bloco que se repete
// só é seguro sob um `if` que confere se ele ainda falta (como `setRail`, `fulfillmentHeader`
// e `deliveryAddress` já faziam); o preparo comum é `tests/geometry/support/openTab.ts`.
//
// Lê os specs e o apoio da geometria pela árvore do TypeScript: a regra é estrutural.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const GEOMETRY = join(appDir, "tests", "geometry");
const GESTURES = new Set(["click", "dblclick", "tap", "press", "check", "uncheck"]);

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sources(path);
    return entry.name.endsWith(".ts") && !entry.name.endsWith(".test.ts") ? [path] : [];
  });
}

/** `expect(<função>).toPass(...)`: a função que o Playwright repete. */
function retriedBody(node: ts.Node): ts.Node | undefined {
  if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)) return undefined;
  if (node.expression.name.text !== "toPass") return undefined;
  const subject = node.expression.expression;
  if (!ts.isCallExpression(subject) || !ts.isIdentifier(subject.expression) || subject.expression.text !== "expect") return undefined;
  const fn = subject.arguments[0];
  return fn && (ts.isArrowFunction(fn) || ts.isFunctionExpression(fn)) ? fn.body : undefined;
}

/** A condição lê a tela: tem um `await` (o `isVisible`, o `getAttribute`), não é constante. */
function readsScreen(condition: ts.Node): boolean {
  return ts.isAwaitExpression(condition) || ts.forEachChild(condition, readsScreen) === true;
}

/** O gesto está num ramo de `if` dentro do bloco cuja condição lê a tela (e não na condição dele). */
function guarded(call: ts.Node, body: ts.Node): boolean {
  for (let child = call, node = call.parent; node && child !== body; child = node, node = node.parent) {
    if (ts.isIfStatement(node) && child !== node.expression && readsScreen(node.expression)) return true;
    if (ts.isConditionalExpression(node) && child !== node.condition && readsScreen(node.condition)) return true;
  }
  return false;
}

/** `arquivo:linha` de cada gesto que o bloco repetido refaz sem conferir a tela. */
function unguardedGestures(name: string, code: string): string[] {
  const source = ts.createSourceFile(name, code, ts.ScriptTarget.Latest, true);
  const found: string[] = [];
  const inBody = (body: ts.Node) => {
    const visit = (node: ts.Node) => {
      const gesture = ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && GESTURES.has(node.expression.name.text);
      if (gesture && !guarded(node, body)) {
        const { line } = source.getLineAndCharacterOfPosition(node.getStart());
        found.push(`${name}:${line + 1} ${node.getText().split("\n")[0]}`);
      }
      ts.forEachChild(node, visit);
    };
    visit(body);
  };
  const walk = (node: ts.Node) => {
    const body = retriedBody(node);
    if (body) inBody(body);
    else ts.forEachChild(node, walk);
  };
  walk(source);
  return found;
}

describe("o bloco que se repete na geometria do PDV", () => {
  it("só refaz um gesto depois de conferir na tela que ele ainda falta", () => {
    const files = sources(GEOMETRY);
    expect(files.length).toBeGreaterThan(0);
    expect(files.flatMap((path) => unguardedGestures(relative(appDir, path), readFileSync(path, "utf8")))).toEqual([]);
  });

  it("a régua acha o gesto sem conferência e aceita o que confere", () => {
    const probe = (code: string) => unguardedGestures("probe.ts", code).length;
    expect(probe("await expect(async () => { await tab.click(); await sale.waitFor(); }).toPass();")).toBe(1);
    expect(probe("await expect(async () => { if (!(await sale.isVisible())) await tab.click(); await sale.waitFor(); }).toPass();")).toBe(0);
    expect(probe("await expect(async () => { if (await tab.click()) return; }).toPass();")).toBe(1);
    expect(probe("await expect(async () => { if (true) await tab.click(); await sale.waitFor(); }).toPass();")).toBe(1);
    expect(probe("await tab.click(); await expect(async () => { await sale.waitFor(); }).toPass();")).toBe(0);
  });
});
