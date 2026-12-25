// A Produção no cânon do kit (PR-B2 do WP-BI-CANON-LAUDO): a série dos lotes no
// período vira os pontos do gráfico de leitura e as linhas do "Dia a dia" (o previsto
// e a perda que antes só existiam no `:hover`, F01), e a tabela produto a produto
// ganha CSV, selo e o "Ver os outros N".
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { BILossPart, BIOverShortRow, BIProductionReport } from "~/types/bi";
import { overShortCsv, showHiddenLabel, verdictColor } from "~/presentation/overShort";
import { formatMoney } from "~/presentation/bi";
import {
  batchMarginLabel,
  batchTracedLabel, stockLossCost,
  bucketAxisLabel,
  finishedPoints,
  ovenCsv,
  ovenRows,
  ovenScale,
  productionBuckets,
  productionDayRows,
  productionDaysCsv,
  productionView,
  showAllLabel,
  yieldPercent,
  yieldPoints,
} from "~/presentation/production";

function day(date: string, started: string, finished: string, loss = "0", lossParts: BILossPart[] = []) {
  return {
    date,
    planned: started,
    started,
    finished,
    loss,
    yield_percent: null,
    full_price: finished,
    discounted: "0",
    loss_parts: lossParts,
  };
}

function part(over: Partial<BILossPart> = {}): BILossPart {
  return {
    kind: "declared",
    kind_label: "Perda declarada",
    quantity: "2",
    quantity_display: "2 un.",
    cause: "Assou demais",
    who: "Ana",
    at: "10:00",
    counts_as_loss: true,
    ...over,
  };
}

const report: BIProductionReport = {
  batch_margins: [],
  stock_losses: [],
  date_from: "2026-10-01",
  date_to: "2026-10-03",
  days: [day("2026-10-01", "100", "90", "10"), day("2026-10-02", "0", "0"), day("2026-10-03", "50", "50")],
  oven_time_by_recipe: [
    { ref: "BGT", label: "Baguette", runs: 8, avg_minutes: "26.6", p50_minutes: "26", p90_minutes: "30.9", avg_planned_minutes: "24.8" },
    { ref: "LEV", label: "Levain", runs: 1, avg_minutes: "33.0", p50_minutes: "33", p90_minutes: "33.0", avg_planned_minutes: "30.0" },
  ],
  oven_time_by_oven: [],
  batches_finished: 3,
  batches_started_assumed: 0,
  batches_measured: 2,
  oven_coverage_percent: 66,
  previous: {
    date_from: "2026-09-28",
    date_to: "2026-09-30",
    batches_finished: 2,
    started_total: "120",
    finished_total: "110",
    loss_total: "10",
    finished_by_day: ["40", "30", "40"],
  },
};

describe("lotes no período: a série do gráfico e do Dia a dia", () => {
  const buckets = productionBuckets(report);

  it("dia sem previsto não tem aproveitamento (sem dado, nunca zero)", () => {
    expect(yieldPercent(90, 100)).toBe(90);
    expect(yieldPercent(0, 0)).toBeNull();
    expect(yieldPoints(buckets).map((p) => p.values.yield)).toEqual([90, null, 100]);
  });

  it("a comparação leva o período anterior dia a dia", () => {
    expect(finishedPoints(buckets)[0]).toEqual({ label: "01/10", values: { finished: 90, previous: 40 } });
    expect(bucketAxisLabel(buckets)).toBe("Dia");
  });

  it("o Dia a dia diz previsto, perda e aproveitamento à vista", () => {
    expect(productionDayRows(buckets)[0]).toMatchObject({ started: "100", finished: "90", loss: "10", yield: "90%" });
    expect(productionDayRows(buckets)[1]!.yield).toBe("sem produção");
  });

  it("o CSV do Dia a dia leva número cru e a causa", () => {
    const csv = productionDaysCsv(buckets);
    expect(csv.header[0]).toBe("Dia");
    expect(csv.header).toContain("Causas da perda");
    expect(csv.rows[1]).toEqual(["02/10", 0, 0, 30, 0, "", "", 0, 0]);
  });

  it("a perda leva a causa de cada parte e o total soma as duas", () => {
    const comCausa = day("2026-10-01", "100", "95", "5", [
      part(),
      part({ kind: "yield_shortfall", kind_label: "Rendeu menos", quantity: "3", quantity_display: "3 un.", cause: "A massa rendeu menos peças" }),
      part({ kind: "yield_overshoot", kind_label: "Rendeu mais", quantity: "1", quantity_display: "1 un.", cause: "Peças maiores", counts_as_loss: false }),
    ]);

    const row = productionDayRows(productionBuckets({ ...report, days: [comCausa] }))[0]!;

    expect(row.loss).toBe("5");
    expect(row.lossCauses).toBe(
      "Perda declarada: 2 (Assou demais) · Rendeu menos: 3 (A massa rendeu menos peças) · Rendeu mais: 1 (Peças maiores), não abate a perda",
    );
  });

  it("o balde soma por causa e não junta duas causas do mesmo tipo", () => {
    const days = Array.from({ length: 121 }, (_, index) =>
      day(new Date(Date.UTC(2026, 0, 1 + index)).toISOString().slice(0, 10), "10", "9", "1"),
    );
    days[0] = day("2026-01-01", "10", "9", "1", [part({ quantity: "2" })]);
    days[1] = day("2026-01-02", "10", "9", "1", [part({ quantity: "1", cause: "Queimou" })]);

    const buckets = productionBuckets({ ...report, days });
    const causas = buckets[0]!.lossCauses;

    expect(causas.map((causa) => causa.cause)).toEqual(["Assou demais", "Queimou"]);
    expect(causas.map((causa) => causa.quantity)).toEqual([2, 1]);
    const texto = productionDayRows([buckets[0]!])[0]!.lossCauses;
    expect(texto).toContain("Assou demais");
    expect(texto).toContain("Queimou");
  });

  it("a célula da perda do Dia a dia desenha a causa", () => {
    const source = readFileSync(new URL("../app/components/ProductionLots.vue", import.meta.url), "utf8");
    expect(source).toMatch(/#loss-cell[\s\S]{0,400}lossCauses/);
  });
});

describe("tempo de forno: tabela com barra e Ver todas", () => {
  it("formata a linha e mede a barra pela maior média", () => {
    const rows = ovenRows(report.oven_time_by_recipe);
    expect(rows[0]).toMatchObject({ label: "Baguette", minutes: 26.6, runs: "8" });
    expect(ovenScale(rows)).toBe(33);
    expect(ovenScale([])).toBe(1);
  });

  it("CSV e rótulo do Ver todas", () => {
    expect(ovenCsv("Receita", report.oven_time_by_recipe).header).toEqual(["Receita", "Média (min)", "p90 (min)", "Armado (min)", "Medições"]);
    expect(showAllLabel(26, { one: "receita", many: "receitas" })).toBe("Ver as 26 receitas");
  });
});

describe("Sobrou ou faltou: a tabela produto a produto", () => {
  const row = { sku: "CRO", name: "Croissant", verdict: "over", made: "40", sold: "30", leftover: "10", soldout_at: "", lost_estimate: "0", typical_sold: "32", leftover_cost_q: 6150 } as BIOverShortRow;

  it("selo na cor do veredito, desconhecido cai em na medida", () => {
    expect(verdictColor("short")).toBe("error");
    expect(verdictColor("over")).toBe("warning");
    expect(verdictColor("???")).toBe("success");
  });

  it("CSV com o veredito por extenso e o custo em reais", () => {
    expect(overShortCsv([row]).rows[0]).toEqual(["Croissant", "CRO", "Sobrou", 40, 30, 0, 10, "", 32, "61,50"]);
  });

  it("o botão diz quantos produtos faltam ver", () => {
    expect(showHiddenLabel(1)).toBe("Ver o outro produto");
    expect(showHiddenLabel(3)).toBe("Ver os outros 3 produtos");
  });

  it("a aba mora na URL: `lots` abre os lotes, `preorders` as encomendas, o resto é o dia", () => {
    expect(productionView("lots")).toBe("lots");
    expect(productionView("preorders")).toBe("preorders");
    expect(productionView(undefined)).toBe("day");
    expect(productionView(["lots"])).toBe("day");
  });
});

describe("custo e margem por lote", () => {
  const row = {
    ref: "WO-1", recipe: "Pão", date: "2026-11-10", revenue_q: 3000, total_q: 1800, margin_q: null,
    cost_status: "complete", gaps: [], output_quantity: "10", traced_quantity: "3",
    lot_status: "open", sells_until: "2026-11-11",
  };

  it("lote em venda diz até quando, em vez de uma margem pela metade", () => {
    expect(batchMarginLabel(row)).toBe("Em venda até 11/11");
    expect(batchMarginLabel({ ...row, sells_until: null })).toBe("Em venda");
    expect(batchMarginLabel({ ...row, lot_status: "untraceable" })).toBe("Lote sem rastreio");
    expect(batchMarginLabel({ ...row, cost_status: "missing", total_q: null })).toBe("Sem custo completo");
  });

  it("a massa mostra o custo e diz que não se vende, mesmo sem custo completo", () => {
    expect(batchMarginLabel({ ...row, lot_status: "material" })).toBe("Insumo da casa, sem venda");
    expect(batchMarginLabel({ ...row, lot_status: "material", cost_status: "missing" })).toBe("Insumo da casa, sem venda");
  });

  it("perda no estoque: custo ausente não vira zero, e a sobra não abate", () => {
    const loss = {
      date: "2026-12-25", at: "14:00", name: "Massa Campagne", lot: "L1", quantity_display: "1 kg", kind: "expired",
      kind_label: "Venceu", cause: "azedou", who: "Ana", cost_q: 600,
    };
    expect(stockLossCost(loss)).toBe(formatMoney(600));
    expect(stockLossCost({ ...loss, cost_q: null })).toBe("Sem custo");
    expect(stockLossCost({ ...loss, kind: "surplus", cost_q: null })).toBe("Não abate a perda");
  });

  it("lote encerrado mostra a margem do lote inteiro e quanto foi rastreado", () => {
    const closed = { ...row, lot_status: "closed", margin_q: 1200 };
    expect(batchMarginLabel(closed)).toBe(formatMoney(1200));
    expect(batchTracedLabel(closed)).toBe("3 de 10");
  });
});
