import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1178 (#4806 item 1, #3630). A sonda de clique da DEV-2026-094 vivia
// fora do repositório, achava o alvo pela posição na lista de botões e pulou 442 alvos
// calada quando a lista mudou entre recargas; as telas com parâmetro (pedido, cliente,
// produto do catálogo, receita) nem abriam. Aqui: a sonda está versionada no kit, cada
// tela com parâmetro tem âncora `data-probe-screen` e caminho concreto, o alvo tem chave
// que sobrevive à mudança da lista, e alvo pulado ou tela que não abre reprova a rodada.

const surfaces = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const planPath = resolve(surfaces, "operator-kit/scripts/clickProbePlan.mjs");
const runnerPath = resolve(surfaces, "operator-kit/scripts/click-probe.mjs");

/** Onde mora a âncora de cada tela com parâmetro. */
const ANCHORS: Record<string, string> = {
  "orders:order": "orders-nuxt/app/pages/[ref].vue",
  "orders:customer": "orders-nuxt/app/pages/customers/[ref].vue",
  "orders:catalog-product": "orders-nuxt/app/components/CatalogProductPanel.vue",
  "production:recipe": "production-nuxt/app/pages/recipes/[ref]/index.vue",
};

type Target = { tag: string; role?: string; label: string; href?: string };
type Row = { app: string; screen: string; path: string; status: string; label?: string; tag?: string };
type Screen = { app: string; screen: string; path: string };
type Plan = {
  SCREENS: Screen[];
  assignKeys: (targets: Target[]) => (Target & { key: string })[];
  locate: (targets: Target[], key: string) => number;
  verdict: (screens: Screen[], results: Row[]) => { ok: boolean; skipped: Row[]; unopened: Screen[]; empty: Screen[] };
  report: (screens: Screen[], results: Row[]) => { ok: boolean; text: string };
};

async function plan(): Promise<Plan> {
  expect(existsSync(planPath), "a sonda de clique está versionada no operator-kit").toBe(true);
  return (await import(/* @vite-ignore */ pathToFileURL(planPath).href)) as Plan;
}

describe("sonda de clique nas telas com parâmetro", () => {
  it("cada tela com parâmetro tem âncora data-probe-screen", () => {
    for (const [id, file] of Object.entries(ANCHORS)) {
      const screen = id.split(":")[1];
      expect(readFileSync(resolve(surfaces, file), "utf8"), `${file} leva a âncora da tela ${screen}`)
        .toContain(`data-probe-screen="${screen}"`);
    }
  });

  it("o plano dá um caminho concreto a cada tela ancorada", async () => {
    const { SCREENS } = await plan();
    expect(SCREENS.map((screen) => `${screen.app}:${screen.screen}`).sort()).toEqual(Object.keys(ANCHORS).sort());
    for (const screen of SCREENS) expect(screen.path, `${screen.screen} sem parâmetro por preencher`).toMatch(/^\/[^[\]:*]+$/);
  });

  it("o alvo é reencontrado pela chave quando a lista muda entre recargas", async () => {
    const { assignKeys, locate } = await plan();
    const before: Target[] = [
      { tag: "button", label: "Editar" },
      { tag: "a", label: "Abrir pedido", href: "/WEB-1" },
      { tag: "button", label: "Recusar" },
    ];
    const key = assignKeys(before)[2]!.key;
    // Entre uma recarga e outra, um aviso ganhou botão antes do alvo: a posição mudou.
    const after: Target[] = [{ tag: "button", label: "Visto" }, ...before];
    expect(after[2]!.label).not.toBe("Recusar");
    expect(after[locate(after, key)]!.label).toBe("Recusar");
    // Dois alvos iguais continuam dois, na ordem da tela.
    const twins = assignKeys([{ tag: "button", label: "Remover" }, { tag: "button", label: "Remover" }]);
    expect(new Set(twins.map((target) => target.key)).size).toBe(2);
    expect(locate(before, "button|Sumiu|#1")).toBe(-1);
  });

  it("alvo pulado ou tela que não abre reprova a rodada", async () => {
    const { verdict, report } = await plan();
    const screens = [{ app: "orders", screen: "order", path: "/WEB-1" }, { app: "orders", screen: "customer", path: "/customers/CLI-1" }];
    const row = (screen: Screen, status: string, label = "Editar"): Row => ({ ...screen, status, label, tag: "button" });
    const measured = [row(screens[0]!, "ok"), row(screens[0]!, "slow"), row(screens[1]!, "no-response"), row(screens[1]!, "excluded", "Imprimir")];
    // Lento e sem resposta são o resultado da medição; fora da medição é declarado.
    expect(verdict(screens, measured).ok).toBe(true);
    for (const status of ["missing", "covered"]) {
      const result = report(screens, [...measured, row(screens[0]!, status, "Recusar")]);
      expect(result.ok, `alvo ${status} reprova`).toBe(false);
      expect(result.text).toContain('REPROVA: alvo pulado');
      expect(result.text).toContain('"Recusar"');
    }
    expect(verdict(screens, [row(screens[0]!, "ok"), { ...screens[1]!, status: "unopened" }]).unopened).toEqual([screens[1]]);
    expect(verdict(screens, [row(screens[0]!, "ok"), { ...screens[1]!, status: "unopened" }]).ok).toBe(false);
    // Tela que abriu e não mediu alvo nenhum não é rodada verde.
    expect(verdict(screens, [row(screens[0]!, "ok")]).ok).toBe(false);
  });

  it("a sonda sai com erro quando o veredito reprova", () => {
    expect(existsSync(runnerPath), "o toque da sonda está versionado").toBe(true);
    const runner = readFileSync(runnerPath, "utf8");
    expect(runner).toContain("process.exitCode = outcome.ok ? 0 : 1");
    expect(runner).toContain("data-probe-screen");
  });
});
