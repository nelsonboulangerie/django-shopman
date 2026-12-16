// A busca pelo código do Pix recolhido em "Aguardando pagamento" acha o pedido (#5189).
//
// Medido em 14/12/2026 em 375 px (jornada N7 do e2e do Gestor): com o Pix de Rui
// recolhido na faixa "Aguardando pagamento (2)", a lupa busca "P19" e a tela responde
// "Nenhum pedido para os filtros atuais", sem faixa. A página contava só os cartões das
// colunas (`visibleCount`), e o vazio vencia a faixa; a faixa, por sua vez, mostrava
// todos os recolhidos, com qualquer busca.
//
// Pronto é: com a busca que acha um pedido recolhido, a contagem o inclui (o vazio não
// aparece) e a faixa mostra ele, e só ele, em 375 e na mesa (as duas colunas da página
// leem a mesma faixa triada). A Lista não desenha a faixa: ali o vazio conta só as linhas.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import * as board from "../app/presentation/board";
import type { OrderCardProjection, TwoZoneQueueProjection } from "../app/types/orders";

const RUI = "WEB-20261201-0P19";
const ANA = "WEB-20261201-0P20";
const LIA = "WEB-20261201-0K31";

function card(over: Partial<OrderCardProjection>): OrderCardProjection {
  return {
    ref: "X", status: "new", status_label: "Novo", channel_ref: "web", channel_display_id: "",
    customer_name: "", items_summary: "1× Pão", fulfillment_type: "pickup", fulfillment_label: "Retirada",
    created_at_iso: "2026-12-01T10:00:00-03:00", elapsed_seconds: 60, awaits_online_payment: false,
    attention: "", actions: [],
    ...over,
  } as OrderCardProjection;
}

const queue = (): TwoZoneQueueProjection => ({
  intake: [
    card({ ref: LIA, customer_name: "Lia", attention: "confirm" }),
    card({ ref: RUI, customer_name: "Rui", awaits_online_payment: true }),
    card({ ref: ANA, customer_name: "Ana", awaits_online_payment: true }),
  ],
  preparing_count: 0,
  prep: [],
  expedition_pickup: [],
  expedition_delivery: [],
  expedition_delivery_transit: [],
  expedition_delivery_count: 0,
  expedition_count: 0,
  total_count: 3,
});

const search = (query: string) => ({ query, channel: "all", sort: "arrival" as const, fulfillment: "all" as const });

describe("#5189: a busca acha o pedido recolhido em Aguardando pagamento", () => {
  it("o código do Pix recolhido conta para o painel, e o vazio não aparece", () => {
    expect(board.foundOnBoard, "a contagem do painel não lê a faixa").toBeTypeOf("function");
    const zones = board.zonesView(queue());
    const opts = search("P19");
    type Zone = (typeof zones)[number];
    const cards = (zone: Zone) => board.triageCards(zone.cards, opts);
    const band = (zone: Zone) => board.triageAwaiting(zone, opts);

    expect(zones.reduce((n, zone) => n + cards(zone).length, 0), "nas colunas não há ninguém").toBe(0);
    expect(board.foundOnBoard(zones, cards, band)).toBe(1);
    const none = search("Z99");
    expect(
      board.foundOnBoard(zones, (z) => board.triageCards(z.cards, none), (z) => board.triageAwaiting(z, none)),
      "busca sem pedido segue vazia",
    ).toBe(0);
    // A Lista não desenha a faixa: ali o vazio conta só as linhas.
    expect(board.foundOnBoard(zones, cards, () => [])).toBe(0);
  });

  it("a faixa mostra o pedido que a busca achou, e só ele", () => {
    expect(board.triageAwaiting, "a faixa não passa pela busca").toBeTypeOf("function");
    const [intake] = board.zonesView(queue());
    expect(board.triageAwaiting(intake!, search("P19")).map((c) => c.ref)).toEqual([RUI]);
    expect(board.triageAwaiting(intake!, search("")).map((c) => c.ref)).toEqual([RUI, ANA]);
    expect(board.triageAwaiting(intake!, search("Z99"))).toEqual([]);
  });

  it("a página conta a faixa no vazio e entrega a faixa triada às colunas, no celular e na mesa", () => {
    const page = readFileSync(new URL("../app/pages/index.vue", import.meta.url), "utf8");
    expect(page).toMatch(/const visibleCount = computed\(\(\) =>\s*foundOnBoard\(zones\.value, triaged, bandOf\)/);
    expect(page).toContain('return view.value === "table" ? [] : triageAwaiting(zone, triageOptions());');
    expect(page).toContain('v-if="hasFilter && !visibleCount"');
    const columns = page.match(/<OrderBoardColumn\b[\s\S]*?\/>/g) ?? [];
    expect(columns).toHaveLength(2);
    for (const column of columns) expect(column).toContain(':zone="boardZone(zone)"');
    expect(page).toContain("awaiting: triageAwaiting(zone, triageOptions())");
    // "1 de N pedidos no painel": o total também conta quem está recolhido na faixa.
    expect(page).toContain('n + z.cards.length + (view.value === "table" ? 0 : (z.awaiting?.length ?? 0))');
  });
});
