// Travas da conformidade V6 da Produção com a v4 (auditoria pdv-prod-compras, ids R*).
// Cada bloco segura uma classe de divergência que já voltou uma vez.
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import {
  formatQty,
  formatQtyUnit,
  joinQty,
  latestPlanTime,
  lotLabelPayload,
  matchLotCode,
  lotPlanLine,
  plannedAsSuggested,
} from "~/presentation/production";
import { suggestionHistory } from "~/presentation/planningReason";
import type {
  ProductionMatrixRowProjection,
  ProductionSuggestionProjection,
  WorkOrderCardProjection,
} from "~/types/production";

const APP = resolve(__dirname, "../../app");
const read = (path: string) => readFileSync(resolve(APP, path), "utf8");

function order(over: Partial<WorkOrderCardProjection> = {}): WorkOrderCardProjection {
  return {
    pk: 1,
    ref: "WO-2026-00020",
    rev: 1,
    recipe_pk: 1,
    recipe_ref: "R",
    recipe_name: "Croissant",
    base_usages: [],
    output_sku: "CRO",
    status: "planned",
    status_label: "",
    tone: "",
    planned_qty: "52",
    started_qty: "",
    finished_qty: "",
    yield_rate: "",
    loss: "",
    operator_ref: "",
    position_ref: "",
    target_date_display: "",
    started_at_display: "",
    created_at_display: "",
    progress_pct: 0,
    can_void: true,
    position_name: "",
    created_at_time: "",
    ...over,
  };
}

function row(over: Partial<ProductionMatrixRowProjection> = {}): ProductionMatrixRowProjection {
  return {
    recipe_pk: 1,
    output_sku: "CRO",
    recipe_name: "Croissant",
    base_usages: [],
    suggestion: null,
    planned_orders: [],
    started_orders: [],
    finished_orders: [],
    planned_qty: "0",
    started_qty: "0",
    finished_qty: "0",
    loss_qty: "0",
    output_unit: "un",
    ...over,
  };
}

describe("R07: número da bancada em português, com unidade", () => {
  it("vírgula decimal, milhar com ponto, grama acima de um quilo vira quilo", () => {
    expect(formatQty("1230.77", "g")).toBe("1,23\u00a0kg");
    expect(formatQty("830.5", "g")).toBe("830,5\u00a0g");
    expect(formatQty("18720", "g")).toBe("18,72\u00a0kg");
    expect(formatQty("52", "un")).toBe("52");
    expect(formatQty("1500", "ml")).toBe("1,5\u00a0l");
    expect(formatQtyUnit("26", "un")).toBe("26\u00a0un.");
  });

  it("prende o número à unidade nos quatro caminhos", () => {
    const quantities = [
      formatQty("18720", "g"),
      formatQty("830.5", "g"),
      formatQty("1500", "ml"),
      formatQtyUnit("26", "un"),
    ];
    for (const quantity of quantities) {
      expect(quantity).toContain("\u00a0");
      expect(quantity).not.toMatch(/ /);
    }
  });

  it("o juntador comum prende número e unidade, e sem unidade fica só o número (#4593)", () => {
    expect(joinQty("2,5", "kg")).toBe("2,5\u00a0kg");
    expect(joinQty("21", "peças")).toBe("21\u00a0peças");
    expect(joinQty("52")).toBe("52");
    expect(joinQty("2", " dz ")).toBe("2\u00a0dz");
    expect(joinQty("700", " ")).toBe("700");
  });

  it("nenhum texto da Produção junta número e unidade à mão com espaço comum (#4593)", () => {
    // Número seguido de unidade, ou de uma variável de unidade, num template ou num `${}`: o
    // caminho é o `joinQty`. Tempo ("12 min", "2 h") não é quantidade e fica fora; a aria-label
    // é lida, não quebra linha.
    const UNIT = String.raw`(?:g|kg|ml|l|L|un\.|peças?|unidades?)\b`;
    const HAND_JOINED = [
      new RegExp(String.raw`\}\} ${UNIT}`),
      new RegExp(String.raw`\}\} \{\{[^}(]*unit[^}(]*\}\}`, "i"),
      new RegExp(String.raw`\$\{[^}]+\} ${UNIT}`),
      new RegExp(String.raw`\$\{[^}]+\} \$\{[^}(]*unit[^}(]*\}`, "i"),
    ];
    const files = (readdirSync(APP, { recursive: true }) as string[]).filter(
      (file) => /\.(vue|ts)$/.test(file) && !file.startsWith("generated"),
    );
    const offenders = files.flatMap((file) =>
      read(file)
        .split("\n")
        .filter((line) => !line.includes("aria-label") && HAND_JOINED.some((pattern) => pattern.test(line)))
        .map((line) => `${file}: ${line.trim()}`),
    );
    expect(offenders).toEqual([]);
  });

  it("a J-P3 de operador acha o aviso com a quantidade presa (#4599)", () => {
    const spec = readFileSync(resolve(APP, "../tests/operator/jp3-zerar-nao-cancela.spec.ts"), "utf8");
    const source = /const STAKES = \/(.+)\/;/.exec(spec)?.[1];
    expect(source).toBeDefined();
    const stakes = new RegExp(source!);
    expect(stakes.test(`${formatQtyUnit("7", "un")} encomendadas: 4 pedidos`)).toBe(true);
    expect(stakes.test("1 un. encomendada: 1 pedido")).toBe(true);
  });

  it("nenhum número cru com ponto decimal na linha dos planejados", () => {
    const grid = read("components/ProductionStageGrid.vue");
    expect(grid).not.toMatch(/<b class="tnum">\{\{ plannedQtyLabel\(row\) \}\}<\/b>/);
    expect(grid).toContain("formatQty(plannedQtyLabel(row), row.output_unit)");
  });

  it("o separador anda colado ao item e some no celular (nunca sobra um · sozinho)", () => {
    const grid = read("components/ProductionStageGrid.vue");
    const item = grid.indexOf("data-planned-item");
    expect(item).toBeGreaterThan(-1);
    expect(grid.indexOf("data-planned-separator")).toBeGreaterThan(item);
    expect(grid).toMatch(/class="pl-0\.5 text-muted-foreground max-sm:hidden"\s+aria-hidden="true"\s+data-planned-separator/);
  });
});

describe("R06: Planejado 15h12 · como sugerido", () => {
  it("a hora é a do plano mais recente", () => {
    const rows = [
      row({ planned_qty: "20", planned_orders: [order({ created_at_time: "09:10" })] }),
      row({ planned_qty: "10", planned_orders: [order({ created_at_time: "15:12" })] }),
    ];
    expect(latestPlanTime(rows)).toBe("15h12");
  });

  it("como sugerido só quando o planejado é o número da sugestão", () => {
    const suggestion = { quantity: "52" } as ProductionSuggestionProjection;
    expect(plannedAsSuggested(row({ suggestion, planned_qty: "52" }))).toBe(true);
    expect(plannedAsSuggested(row({ suggestion, planned_qty: "50" }))).toBe(false);
  });

  // WP-F17 (P1-05): o "como sugerido" é o que o plano gravou, não a sugestão de agora.
  it("como sugerido pela sugestão que o lote gravou, mesmo que a de agora tenha mudado", () => {
    const now = { quantity: "50" } as ProductionSuggestionProjection;
    const lot = [order({ planned_qty: "42", suggested_qty: "42" })];
    expect(plannedAsSuggested(row({ suggestion: now, planned_qty: "42", planned_orders: lot }))).toBe(true);
    expect(lotPlanLine(row({ suggestion: now, planned_qty: "42", planned_orders: lot }))).toBe("");
  });

  it("o lote corrigido diz Sugerido 42, planejado 36", () => {
    const lot = [order({ planned_qty: "36", suggested_qty: "42" })];
    const planned = row({ suggestion: { quantity: "42" } as ProductionSuggestionProjection, planned_qty: "36", planned_orders: lot });
    expect(plannedAsSuggested(planned)).toBe(false);
    expect(lotPlanLine(planned)).toBe("Sugerido 42, planejado 36");
  });

  it("lote sem sugestão gravada não inventa a frase", () => {
    const lot = [order({ planned_qty: "36", suggested_qty: "" })];
    expect(lotPlanLine(row({ planned_qty: "36", planned_orders: lot }))).toBe("");
  });
});

describe("R09: o desfecho de cada dia da amostra no Por quê", () => {
  it('"Acabou às 10h40 em 3 dos últimos 4 sábados", com a nota da projeção', () => {
    const suggestion = {
      soldout_days: 3,
      sample_size: 8,
      same_weekday: true,
      waste_percent: 0,
      waste_discounted: false,
      season_fallback: false,
      season_label: "",
      recent_days: [
        { date: "2026-09-05", date_display: "05/09", outcome: "soldout", soldout_at: "10:40" },
        { date: "2026-09-12", date_display: "12/09", outcome: "soldout", soldout_at: "10:20" },
        { date: "2026-09-19", date_display: "19/09", outcome: "ok", soldout_at: "" },
        { date: "2026-09-26", date_display: "26/09", outcome: "soldout", soldout_at: "11:05" },
      ],
    } as unknown as ProductionSuggestionProjection;
    const [line] = suggestionHistory(suggestion, "2026-10-03");
    expect(line!.text).toBe("Acabou às 10h40 em 3 dos últimos 4 sábados");
    expect(line!.note).toBe("a projeção já soma o que deixou de vender");
  });
});

describe("R19: a etiqueta do lote abre o lote", () => {
  const orders = [
    { ref: "WO-2026-00020", output_sku: "CRO" },
    { ref: "WO-2026-00021", output_sku: "KUP" },
  ];
  it("lê o QR da etiqueta de preparo, o código do lote e o SKU", () => {
    expect(matchLotCode(lotLabelPayload("KUP"), orders)?.ref).toBe("WO-2026-00021");
    expect(matchLotCode("wo-2026-00020", orders)?.output_sku).toBe("CRO");
    expect(matchLotCode("CRO", orders)?.ref).toBe("WO-2026-00020");
    expect(matchLotCode("nada", orders)).toBeNull();
  });

  // WP-F21 (P1-28): a etiqueta é uma por receita e o QR leva os lotes dela.
  describe("dois lotes do mesmo produto", () => {
    const first = { ref: "WO-2026-00030", output_sku: "CRO" };
    const second = { ref: "WO-2026-00031", output_sku: "CRO" };
    const otherLabel = { ref: "WO-2026-00032", output_sku: "CRO" };
    const label = lotLabelPayload("CRO", [first.ref, second.ref]);

    it("o QR leva o SKU e os lotes da etiqueta", () => {
      expect(label).toBe("shopman-lote:CRO:WO-2026-00030,WO-2026-00031");
      expect(lotLabelPayload("CRO")).toBe("shopman-lote:CRO");
    });

    it("a etiqueta abre o primeiro lote em produção", () => {
      expect(matchLotCode(label, [first, second, otherLabel])?.ref).toBe(first.ref);
    });

    it("finalizado o primeiro, a mesma etiqueta abre o segundo", () => {
      expect(matchLotCode(label, [second, otherLabel])?.ref).toBe(second.ref);
    });

    it("nunca abre lote de outra etiqueta, mesmo do mesmo produto", () => {
      expect(matchLotCode(label, [otherLabel])).toBeNull();
    });
  });
});

describe("R10/R11/R16: cabeçalho", () => {
  it("sem 'Voltar para hoje' solto ao lado do dia nas telas do dia", () => {
    for (const file of ["components/ProductionStageGrid.vue", "pages/close.vue"]) {
      expect(read(file)).toContain('class="[&_[data-period-today]]:hidden"');
    }
  });

  // #3676 (P2-14): o dia vai ao seletor do cabeçalho, como na Finalização; o subtítulo
  // não o repete, e o ⋯ não esconde mais "Dia anterior".
  it("Qualidade: o dia no seletor do cabeçalho, o subtítulo sem o dia, sem sobrelinha", () => {
    const quality = read("pages/quality.vue");
    expect(quality).toContain(':subtitle="qualitySubtitle"');
    expect(quality).not.toContain("Lotes fechados hoje' : 'Lotes fechados no dia'");
    expect(quality).toMatch(/<OperatorPeriodPicker/);
    expect(quality).toContain('label="Data dos lotes"');
    expect(quality).not.toContain("Dia anterior");
  });

  it("o ao vivo mora no #status do cabeçalho do kit (no celular, a 2ª linha da barra)", () => {
    const header = read("components/ProductionHeader.vue");
    expect(header).toContain("data-header-subtitle");
    expect(header).toMatch(/<template #status>\s*<OperatorLiveStatus/);
    // Sem régua própria: o kit escolhe o desenho do celular pelo CSS.
    expect(header).not.toContain("useMediaQuery");
  });
});
