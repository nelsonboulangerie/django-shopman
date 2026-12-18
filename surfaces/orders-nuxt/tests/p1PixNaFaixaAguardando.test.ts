// A P1 procura o pedido que espera o Pix onde o Gestor o põe (#5495).
//
// Medido na 1ª rodada das jornadas do Gestor na CI (run 50175912235, 17/12/2026): a P1
// esperou 60 s pelo cartão do pedido NB-261217-E23 na coluna Novos e reprovou. A captura
// mostra o pedido lá, na faixa "Aguardando pagamento (1)" do fim da coluna. É a escolha
// do dono de 25/11/2026 (DEV-2026-091, PR #3614): o pedido que só espera o Pix não vira
// cartão; fica recolhido na faixa, com o código que abre o pedido e "Aguardando Pix há
// N min". A P1 nasceu antes (21/11) e ficou procurando o cartão.
//
// Pronto é: o painel põe o Pix por pagar na faixa e não nos cartões de Novos; a P1 procura
// ali, pelas marcas que a faixa desenha, e não espera cartão nenhum antes do prazo; depois
// do prazo, confere que o pedido saiu do cartão e da faixa.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import * as board from "../app/presentation/board";
import { awaitingPayment } from "../app/presentation/queue";
import type { OrderCardProjection, TwoZoneQueueProjection } from "../app/types/orders";

const SONIA = "NB-261217-E23";

function card(over: Partial<OrderCardProjection>): OrderCardProjection {
  return {
    ref: "X", status: "new", status_label: "Novo", channel_ref: "web", channel_display_id: "",
    customer_name: "", items_summary: "1× Croissant", fulfillment_type: "pickup", fulfillment_label: "Retirada",
    created_at_iso: "2026-12-17T10:00:00-03:00", elapsed_seconds: 60, awaits_online_payment: false,
    attention: "", actions: [],
    ...over,
  } as OrderCardProjection;
}

const queue = (): TwoZoneQueueProjection => ({
  intake: [
    card({
      ref: SONIA, customer_name: "Sônia", total_display: "R$ 13,00",
      awaits_online_payment: true, payment_method_label: "Pix",
    }),
  ],
  preparing_count: 0,
  prep: [],
  expedition_pickup: [],
  expedition_delivery: [],
  expedition_delivery_transit: [],
  expedition_delivery_count: 0,
  expedition_count: 0,
  total_count: 1,
});

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const spec = () => read("./operator/p1-pix-que-nao-confirma.spec.ts");
const band = () => read("../app/components/AwaitingPaymentBand.vue");

describe("#5495: a P1 acha o Pix por pagar na faixa Aguardando pagamento", () => {
  it("o painel põe o Pix por pagar na faixa de Novos, e não nos cartões", () => {
    const [novos] = board.zonesView(queue());
    expect(novos!.key).toBe("intake");
    expect(novos!.cards.map((c) => c.ref)).toEqual([]);
    const rows = awaitingPayment(novos!.awaiting ?? [], Date.parse("2026-12-17T10:02:00-03:00"));
    expect(rows.map((r) => r.ref)).toEqual([SONIA]);
    expect(rows[0]!.wait).toMatch(/^Aguardando Pix há /);
  });

  it("a P1 procura o pedido pelas marcas que a faixa desenha", () => {
    const source = spec();
    const marks = [...source.matchAll(/\[(data-queue-awaiting-payment(?:-row)?)[\]=]/g)].map((m) => m[1]!);
    expect(new Set(marks), "a P1 não procura na faixa").toEqual(
      new Set(["data-queue-awaiting-payment", "data-queue-awaiting-payment-row"]),
    );
    const component = band();
    for (const mark of marks) expect(component, `a faixa não desenha ${mark}`).toContain(mark);
    // O botão que a P1 abre tem o rótulo da faixa.
    expect(source).toContain("name: /^Aguardando pagamento \\(\\d+\\)$/");
    expect(component).toContain(":label=\"`Aguardando pagamento (${rows.length})`\"");
  });

  it("antes do prazo a P1 não espera cartão; depois, o pedido sai do cartão e da faixa", () => {
    const source = spec();
    const [before, after] = source.split("await travelTo(");
    expect(after, "a P1 não passa o relógio").toBeDefined();
    // Antes do prazo, o cartão só aparece para provar que não existe.
    const cardUses = [...before!.matchAll(/expect\(orderCard\(gestor, ref\)\)\.(\w+)\(/g)].map((m) => m[1]);
    expect(cardUses).toEqual(["toHaveCount"]);
    expect(before).toContain("expect(orderCard(gestor, ref)).toHaveCount(0)");
    expect(before).toMatch(/row = await awaitingPaymentRow\(gestor, ref\);\s*await expect\(row\)\.toBeVisible\(/);
    expect(after).toContain("await expect(orderCard(gestor, ref)).toHaveCount(0");
    expect(after).toContain("await expect(await awaitingPaymentRow(gestor, ref)).toHaveCount(0");
  });
});
