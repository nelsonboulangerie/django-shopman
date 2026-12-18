// As jornadas de operador do Gestor (tests/operator) só rodam numa pilha de verdade, na CI
// consultiva (gestor-journeys.yml). Na primeira rodada (#5490), três reprovaram porque a
// spec ficou para trás de mudanças deliberadas do produto (#5492, #5493, #5494). Esta trava
// de fonte, barata, prende cada uma à fonte do comportamento que ela mede.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const root = join(dirname(fileURLToPath(import.meta.url)), "../../..");
const read = (path: string) => readFileSync(join(root, path), "utf8");
const journey = (name: string) => read(`surfaces/orders-nuxt/tests/operator/${name}.spec.ts`);

describe("as jornadas do Gestor medem o produto de hoje", () => {
  it("J2: a recusa por falta mostra ao cliente a frase da lista única de motivos", () => {
    const reasons = read("shopman/shop/services/cancel_reasons.py");
    const outOfStock = reasons.match(/key="out_of_stock",\s*label="([^"]+)",\s*customer_text="([^"]+)"/);
    expect(outOfStock, "out_of_stock na lista única").not.toBeNull();
    const [, label, customerText] = outOfStock!;
    const spec = journey("j2-recusar-com-motivo");
    expect(spec).toContain(`getByRole("radio", { name: "${label}" })`);
    expect(spec, "a frase que o cliente lê é a da lista única").toContain(`const OUT_OF_STOCK_TEXT = "${customerText}";`);
    expect(spec, "no diálogo, antes de confirmar").toContain("dialog.getByText(OUT_OF_STOCK_TEXT)");
    expect(spec, "na loja, depois da recusa").toContain("store.getByText(OUT_OF_STOCK_TEXT)");
  });

  it("J6: o cancelamento do lote escolhe um motivo que a tela oferece, antes de confirmar", () => {
    const stakes = read("surfaces/production-nuxt/app/components/LotVoidStakes.vue");
    const presets = [...(stakes.match(/const REASONS = \[([^\]]+)\]/)?.[1] ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    expect(presets.length, "os motivos comuns do LotVoidStakes").toBeGreaterThan(0);
    const spec = journey("j6-lote-cancelado-promessa-em-risco");
    const chosen = presets
      .map((preset) => spec.indexOf(`getByRole("button", { name: "${preset}"`))
      .filter((at) => at >= 0);
    expect(chosen.length, "a jornada toca um motivo comum").toBeGreaterThan(0);
    const confirm = spec.indexOf("await confirmVoid.click()");
    expect(confirm, "a jornada confirma o cancelamento").toBeGreaterThan(-1);
    expect(Math.min(...chosen), "o motivo vem antes do confirmar").toBeLessThan(confirm);
    const waits = spec.indexOf("expect(confirmVoid, ");
    expect(waits, "sem motivo, a jornada vê o confirmar parado").toBeGreaterThan(-1);
    expect(waits).toBeLessThan(Math.min(...chosen));
    // Depois do toque, o motivo fica marcado e o confirmar habilita, antes do clique.
    for (const after of ['toHaveAttribute("aria-pressed", "true")', "expect(confirmVoid).toBeEnabled()"]) {
      const at = spec.indexOf(after);
      expect(at, after).toBeGreaterThan(Math.min(...chosen));
      expect(at, after).toBeLessThan(confirm);
    }
  });

  it("J-P4: o previsto se confirma pelo botão que diz a quantidade", () => {
    const panel = read("surfaces/production-nuxt/app/components/LotStartPanel.vue");
    expect(panel).toContain("`Confirmar ${formatQtyUnit(qty || '0', row?.output_unit ?? '')}`");
    const spec = journey("jp4-rendeu-menos-que-o-encomendado");
    const pattern = spec.match(/startDialog\.getByRole\("button", \{ name: new RegExp\(`(.+?)`\) \}\)/)?.[1];
    expect(pattern, "o Confirmar do diálogo de início é achado pela quantidade").toBeDefined();
    // O rótulo que a grade mostra (ProductionStageGrid.test.ts): número, espaço rígido, "un.".
    const label = new RegExp(pattern!.replace("${previsto}", "30").replaceAll("\\\\", "\\"));
    expect(label.test("Confirmar 30 un.")).toBe(true);
    expect(label.test("Confirmar")).toBe(false);
    // A Finalização diz o previsto como a tela de fechamento o escreve.
    expect(read("surfaces/production-nuxt/app/components/QcCloseScreen.vue")).toContain("Previsto: {{ qtyWithUnit(anchor.anchor) }}");
    expect(spec).toContain("getByText(`Previsto: ${previsto} un.`)");
  });
});
