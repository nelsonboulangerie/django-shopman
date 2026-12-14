import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1185 (#5149): duas decisões da sonda de clique sobre o painel do
// produto do Catálogo. (1) A aba que já está aberta não tem o que responder: sai da
// medição com o motivo no relatório, em vez de aparecer toda madrugada como "sem
// resposta". (2) O painel que começa a sair (`data-state="closed"`) é a resposta de
// quem tocou em fechar: ele agora sai de cena com o produto que mostrava, sem trocar o
// texto, e a sonda só via o toque quando o painel sumia do DOM, depois da animação.

const scripts = resolve(dirname(fileURLToPath(import.meta.url)), "../scripts");
const screens = [{ app: "orders", screen: "catalog-product", path: "/catalog?sku=PAO" }];

type Target = { tag: string; role?: string; label: string; external?: boolean; current?: boolean };
type Plan = {
  outOfMeasure?: (target: Target) => { note?: string } | null;
  report: (screens: unknown[], results: unknown[]) => { ok: boolean; text: string; excluded: number; noResponse: number };
};

describe("sonda de clique: o que é resposta e o que não se mede", () => {
  it("a aba já aberta fica fora da medição, com o motivo; as outras são medidas", async () => {
    const plan = (await import(/* @vite-ignore */ pathToFileURL(resolve(scripts, "clickProbePlan.mjs")).href)) as Plan;
    expect(typeof plan.outOfMeasure, "o plano decide o que fica fora da medição").toBe("function");
    const outOfMeasure = plan.outOfMeasure!;
    expect(outOfMeasure({ tag: "button", role: "tab", label: "Geral", current: true })).toEqual({ note: "aba já aberta" });
    expect(outOfMeasure({ tag: "button", role: "tab", label: "Fiscal", current: false })).toBeNull();
    expect(outOfMeasure({ tag: "button", label: "Fechar" })).toBeNull();
    // O que já ficava de fora continua, sem motivo novo.
    expect(outOfMeasure({ tag: "button", label: "Imprimir" })).toEqual({});
    expect(outOfMeasure({ tag: "a", label: "Abrir no iFood", external: true })).toEqual({});

    const row = { ...screens[0]!, tag: "button", label: "Geral" };
    const result = plan.report(screens, [
      { ...row, label: "Fiscal", status: "ok", first_ms: 24 },
      { ...row, status: "excluded", ...outOfMeasure({ tag: "button", role: "tab", label: "Geral", current: true }) },
    ]);
    expect(result.ok).toBe(true);
    expect(result.noResponse).toBe(0);
    expect(result.text).toContain('fora da medição: orders /catalog?sku=PAO button "Geral" (aba já aberta)');
  });

  it("o toque marca a aba ativa e lê o painel que começa a sair", () => {
    const runner = readFileSync(resolve(scripts, "click-probe.mjs"), "utf8");
    expect(runner).toContain('current: el.getAttribute("role") === "tab" && el.getAttribute("aria-selected") === "true"');
    expect(runner).toContain("const out = outOfMeasure(target);");
    expect(runner).toContain(`const panel = scope.matches('[role="dialog"]') ? scope.getAttribute("data-state") : "";`);
    expect(runner).toMatch(/return \[location\.href, busy, barOn, overlays, panel,/);
  });
});
