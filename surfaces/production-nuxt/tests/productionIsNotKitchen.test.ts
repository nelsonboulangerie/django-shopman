// Produção é Produção; Cozinha é o preparo na hora (dono, 21/12/2026):
//
//   "Toda vez que você fala cozinha, genericamente, confunde! Produção é produção!
//    Produção aqui faz os pães, essencialmente. Cozinha é preparo/lanches/kds..."
//
// A Produção faz os pães e o que vai à vitrine em lote (planeja, confirma e finaliza o
// lote). A Cozinha é o KDS: as estações de preparo na hora (cafés, lanches), o "Enviar à
// cozinha" do PDV, o "Pronto" e o Painel de retirada. Este app é a Produção, então a
// palavra "cozinha" não aparece nele, nem em comentário, teste ou README: quem lê o código
// aprende a palavra errada e a devolve à tela.
//
// A trava recusa; não escreve a troca. Quem produz é "a Produção" ou "quem produz";
// a bancada é "a bancada". Regra completa: `docs/reference/suite-vocabulary.md` §1.
// A irmã do servidor: `shopman/backstage/tests/test_vocabulario_producao_nao_e_cozinha.py`.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");
const SELF = "tests/productionIsNotKitchen.test.ts";
const SKIP_DIRS = new Set(["generated", "node_modules", ".nuxt", ".output", "test-results", "playwright-report"]);
const TEXT = /\.(vue|ts|mjs|js|md|json)$/;

// Onde a palavra é CERTA dentro do app: fala do app da Cozinha (o KDS), não de quem
// produz. Lista nominal de propósito: a exceção que cresce sem ninguém olhar é como a
// regra morre. Cada uma diz o arquivo, o trecho exato e o porquê.
const ALLOWED: Array<{ file: string; text: string; why: string }> = [
  {
    file: "app/pages/board.vue",
    text: "o mesmo mapa do Gestor e da Cozinha",
    why: "o mapa de cor do tempo é o mesmo do app da Cozinha (KDS)",
  },
];

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (SKIP_DIRS.has(name)) return [];
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path);
    return TEXT.test(name) ? [path] : [];
  });
}

describe("o app de Produção não chama a Produção de Cozinha", () => {
  const sources = files(ROOT).filter((path) => relative(ROOT, path) !== SELF);

  it("varre o app inteiro: telas, servidor, testes e README", () => {
    const tops = new Set(sources.map((path) => relative(ROOT, path).split("/")[0]));
    expect(sources.length).toBeGreaterThan(100);
    for (const top of ["app", "server", "tests", "README.md"]) expect(tops).toContain(top);
  });

  it('não diz "cozinha" onde a palavra é Produção', () => {
    const hits = sources.flatMap((path) => {
      const rel = relative(ROOT, path);
      return readFileSync(path, "utf8")
        .split("\n")
        .map((line, index) => ({ line, index }))
        .filter(({ line }) => /cozinha/i.test(line))
        .filter(({ line }) => !ALLOWED.some((ok) => ok.file === rel && line.includes(ok.text)))
        .map(({ line, index }) => `${rel}:${index + 1}: ${line.trim()}`);
    });
    expect(hits).toEqual([]);
  });

  it("cada exceção ainda existe (exceção vencida sai da lista)", () => {
    for (const ok of ALLOWED) {
      expect(readFileSync(join(ROOT, ok.file), "utf8"), `${ok.file}: ${ok.why}`).toContain(ok.text);
    }
  });
});
