import { fixtureActions } from "./support/orderActions";
import { describe, expect, it } from "vitest";

import {
  buildRidesLabel,
  alertMessageWithSchedule,
  schedulePromise,
  appendTag,
  bulkableRefs,
  changeBackSuggestionQ,
  dispatchAsksChange,
  cardAffordances,
  channelOptions,
  elapsedLabel,
  equipmentOutLabel,
  MAX_RIDE_STOPS,
  equipmentOutLine,
  flattenZones,
  lucideIcon,
  fulfillmentCounts,
  joinFacts,
  matchesChannel,
  matchesFulfillment,
  matchesQuery,
  newlyTreatableOrderRefs,
  attentionCard,
  attentionKeyRef,
  treatableAttentionKeys,
  treatableOrderRefs,
  nextSort,
  preorderGroups,
  resolveShortcut,
  rowsToCsv,
  sortCards,
  splitRef,
  statusTone,
  timerTone,
  toneBadge,
  triageCards,
  zonesView,
  negotiationZoneView,
  zoneEmptyText,
  confirmationRemainingLabel,
  deadlineTone,
  realtimeIndicator,
  situationAfterContinua,
} from "../app/presentation/board";
import { moneyInput } from "../../operator-kit/app/presentation/custody";
import type {
  OrderCardProjection,
  TwoZoneQueueProjection,
} from "../app/types/orders";

const card = (
  over: Partial<OrderCardProjection> = {},
): OrderCardProjection => ({
  ref: "WEB-20260625-0007",
  status: "accepted",
  status_label: "Confirmado",
  channel_ref: "web",
  channel_name: "Loja online",
  channel_icon: "language",
  customer_name: "Ana",
  created_at_iso: "",
  server_now_iso: "",
  elapsed_seconds: 30,
  timer_class: "timer-ok",
  items_summary: "2× Pão · 1× Café",
  items_count: 3,
  total_display: "R$ 15,00",
  fulfillment_label: "Retirada",
  fulfillment_type: "pickup",
  can_confirm: false,
  can_advance: true,
  next_status: "preparing",
  payment_method: "cash",
  payment_method_label: "Dinheiro",
  ifood_cancellation_notice: "",
  ifood_schedule_label: "",
  ifood_remote_ahead_label: "",
  ifood_negotiations: [],
  payment_status: "pending",
  payment_pending: true,
  can_settle_delivery_cash: false,
  fiscal_status: "",
  has_customer_note: false,
  is_gift: false,
  gift_has_recipient: false,
  assigned_operator: "",
  awaiting_work_orders: [],
  change_out_suggested_q: 0,
  change_out_q: 0,
  change_back_pending: false,
  change_label: "",
  equipment_options: [],
  equipment_label: "",
  equipment_back_pending: false,
  dispatch_needs_machine: false,
  trip_with: [],
  courier_return_orders: [],
  courier_return_lines: [],
  actions: fixtureActions({
    can_advance: true,
    advance_label: "Iniciar preparo",
    ...over,
  }),
  ...over,
});

describe("statusTone", () => {
  it("maps lifecycle statuses to functional tones", () => {
    expect(statusTone("new")).toBe("info");
    expect(statusTone("preparing")).toBe("warning");
    expect(statusTone("ready")).toBe("success");
    expect(statusTone("cancelled")).toBe("danger");
    expect(statusTone("whatever")).toBe("neutral");
  });
  it("toneBadge returns a class string per tone", () => {
    expect(toneBadge("danger")).toContain("text-error");
    expect(toneBadge("neutral")).toContain("muted");
  });
});

describe("deadlineTone", () => {
  // O tom vem do que FALTA, não do que passou: um pedido de 7 minutos com 10 de
  // prazo está tranquilo, e um de 7 com 8 está para vencer. Foi essa conta que
  // ninguém fez na homologação de 19/09, seis vezes seguidas.
  const now = Date.parse("2026-09-19T18:50:00Z");
  const em = (seconds: number) => new Date(now + seconds * 1000).toISOString();

  it("avisa em âmbar nos três minutos finais, sem chamar futuro de atraso", () => {
    expect(deadlineTone(em(5), now)).toBe("warning");
    expect(deadlineTone(em(60), now)).toBe("warning");
    expect(deadlineTone(em(180), now)).toBe("warning");
  });

  it("fica calmo com folga", () => {
    expect(deadlineTone(em(181), now)).toBe("neutral");
    expect(deadlineTone(em(3600), now)).toBe("neutral");
  });

  it("prazo vencido é o mais urgente que existe, não some", () => {
    expect(deadlineTone(em(-30), now)).toBe("late");
  });

  it("sem prazo ou com data ilegível não pinta alarme", () => {
    expect(deadlineTone("", now)).toBe("neutral");
    expect(deadlineTone("amanhã cedo", now)).toBe("neutral");
  });
});

describe("timerTone", () => {
  it("maps timer_class to urgency", () => {
    expect(timerTone("timer-ok")).toBe("neutral");
    expect(timerTone("timer-warning")).toBe("warning");
    expect(timerTone("timer-urgent")).toBe("late");
    expect(timerTone("timer-muted")).toBe("neutral");
  });
});

describe("lucideIcon", () => {
  it("translates Material ligatures to lucide names", () => {
    expect(lucideIcon("language")).toBe("globe");
    expect(lucideIcon("local_shipping")).toBe("bike");
  });
  it("passes through unknown names and falls back to circle", () => {
    expect(lucideIcon("rocket")).toBe("rocket");
    expect(lucideIcon("")).toBe("circle");
  });
});

describe("splitRef", () => {
  it("splits a ref into prefix + short code", () => {
    expect(splitRef("WEB-20260625-0007")).toEqual({
      prefix: "WEB-20260625-",
      code: "0007",
    });
    expect(splitRef("ABC")).toEqual({ prefix: "", code: "ABC" });
  });
});

describe("elapsedLabel", () => {
  it("formats seconds, minutes and hours compactly", () => {
    expect(elapsedLabel(45)).toBe("45s");
    expect(elapsedLabel(90)).toBe("1m");
    expect(elapsedLabel(3 * 60)).toBe("3m");
    expect(elapsedLabel(65 * 60)).toBe("1h 5m");
    expect(elapsedLabel(120 * 60)).toBe("2h");
  });
});

describe("zonesView", () => {
  const queue = (): TwoZoneQueueProjection => ({
    intake: [card({ ref: "A", status: "new" })],
    preparing_count: 1,
    prep: [card({ ref: "B" }), card({ ref: "C" })],
    expedition_pickup: [card({ ref: "D", status: "ready" })],
    expedition_delivery: [card({ ref: "E", status: "ready" })],
    expedition_delivery_transit: [card({ ref: "F", status: "dispatched" })],
    expedition_delivery_count: 2,
    expedition_count: 3,
    total_count: 6,
    service_day: "2026-09-16",
    service_day_ends_at: "2026-09-17T00:00:00-03:00",
    preorders: [],
    preorders_count: 0,
    ifood_negotiation_orders: [],
  });

  it("groups the two-zone queue into three columns with merged Saída", () => {
    const zones = zonesView(queue());
    expect(zones.map((z) => z.key)).toEqual(["intake", "prep", "expedition"]);
    expect(zones[0]!.count).toBe(1);
    expect(zones[1]!.count).toBe(2);
    expect(zones[2]!.count).toBe(3); // pickup + delivery + transit
    expect(zones[2]!.cards.map((c) => c.ref)).toEqual(["D", "E", "F"]);
  });

  // ⚠️ As três colunas mostravam a MESMA frase — "Nada por aqui agora." — e "aqui"
  // não é lugar nenhum: quem olha de longe não sabe se acabou a entrada, o preparo
  // ou a saída. Cada zona diz o seu, e nenhuma repete a outra.
  it("cada coluna vazia nomeia a própria zona", () => {
    const texts = zonesView(queue()).map((zone) => zoneEmptyText(zone.key));
    expect(texts).toEqual([
      "Nenhum pedido novo agora.",
      "Nenhum pedido em preparo agora.",
      "Nenhum pedido para retirada ou entrega agora.",
    ]);
    expect(new Set(texts).size).toBe(3);
  });

  // O pedido do iFood já entregue com negociação aberta não está em etapa nenhuma: no
  // painel em abas (celular, tablet em pé) ele ganha a aba "Negociação", senão some.
  it("a aba Negociação junta só o que está fora das etapas, e some sem nenhum", () => {
    expect(negotiationZoneView(queue())).toBeNull();
    const zone = negotiationZoneView({
      ...queue(),
      ifood_negotiation_orders: [
        card({ ref: "B" }),
        card({ ref: "IFOOD-DONE", status: "completed" }),
      ],
    });
    expect(zone?.key).toBe("negotiation");
    expect(zone?.title).toBe("Negociação");
    expect(zone?.cards.map((c) => c.ref)).toEqual(["IFOOD-DONE"]);
    expect(zone?.count).toBe(1);
    expect(zoneEmptyText("negotiation")).toBe(
      "Nenhuma negociação do iFood esperando resposta.",
    );
  });
});

describe("schedulePromise — a encomenda se anuncia (WP-G01)", () => {
  it("outro dia: a palavra Encomenda à frente da frase do servidor", () => {
    expect(
      schedulePromise({ schedule_label: "Amanhã · A partir das 15h", schedule_state: "future" }),
    ).toEqual({
      label: "Encomenda · Amanhã · A partir das 15h",
      color: "neutral",
      icon: "i-lucide-calendar-clock",
      state: "future",
    });
  });

  it("hoje com hora combinada: a hora, sem a palavra Encomenda", () => {
    expect(
      schedulePromise({ schedule_label: "Hoje · 14h às 14h30", schedule_state: "today" })?.label,
    ).toBe("Hoje · 14h às 14h30");
  });

  it("vencida: o nome próprio do passado, em vermelho", () => {
    const promise = schedulePromise({
      schedule_label: "Era para ontem · A partir das 15h",
      schedule_state: "overdue",
    });
    expect(promise?.label).toBe("Era para ontem · A partir das 15h");
    expect(promise?.color).toBe("error");
  });

  it("sem combinado, nada", () => {
    expect(schedulePromise({ schedule_label: "", schedule_state: "" })).toBeNull();
    expect(schedulePromise({ schedule_label: "Amanhã · A partir das 15h", schedule_state: "" })).toBeNull();
  });

  it("o sino diz a mesma frase do cartão antes do texto do aviso", () => {
    expect(
      alertMessageWithSchedule({
        message: "O pedido T09 espera aceite.",
        order_schedule_label: "Amanhã · A partir das 15h",
        order_schedule_state: "future",
      }),
    ).toBe("Encomenda · Amanhã · A partir das 15h. O pedido T09 espera aceite.");
    expect(alertMessageWithSchedule({ message: "O pedido T09 espera aceite." })).toBe(
      "O pedido T09 espera aceite.",
    );
  });
});

describe("preorderGroups", () => {
  const preorderCard = (ref: string, date: string, label: string) =>
    card({
      ref,
      is_preorder: true,
      commitment_date: date,
      commitment_date_display: label,
    });

  it("groups future preorders by commitment date preserving server order", () => {
    const groups = preorderGroups({
      preorders: [
        preorderCard("P1", "2026-07-17", "amanhã"),
        preorderCard("P2", "2026-07-17", "amanhã"),
        preorderCard("P3", "2026-07-19", "sáb, 19/07"),
      ],
    });
    expect(groups.map((g) => g.label)).toEqual(["amanhã", "sáb, 19/07"]);
    expect(groups[0]!.cards.map((c) => c.ref)).toEqual(["P1", "P2"]);
    expect(groups[1]!.cards.map((c) => c.ref)).toEqual(["P3"]);
  });

  it("returns no groups when the queue has no preorders", () => {
    expect(preorderGroups({ preorders: [] })).toEqual([]);
  });
});

describe("cardAffordances", () => {
  it("offers confirm + reject for a new order", () => {
    const refs = cardAffordances(
      card({ can_confirm: true, can_advance: false }),
    ).map((a) => a.ref);
    expect(refs).toContain("confirm");
    expect(refs).toContain("reject");
    expect(refs).not.toContain("advance");
  });
  it("offers advance for a confirmed order", () => {
    const refs = cardAffordances(
      card({ can_confirm: false, can_advance: true }),
    ).map((a) => a.ref);
    expect(refs).toEqual(["advance"]);
  });
  it("adds settle_cash when delivery cash is collectable", () => {
    const pickup = cardAffordances(
      card({ can_settle_delivery_cash: true }),
    ).find((a) => a.ref === "settle_cash");
    const delivery = cardAffordances(
      card({ can_settle_delivery_cash: true, fulfillment_type: "delivery" }),
    ).find((a) => a.ref === "settle_cash");
    expect(pickup?.label).toBe("Receber na retirada");
    expect(delivery?.label).toBe("Acertar entrega");
  });
  // Beta 05/11 (PDV2-03): "Bloqueado" e "Iniciar preparo" no mesmo cartão.
  it("o avanço travado diz o que espera, não o verbo que não acontece", () => {
    const blocked = card({
      advance_block_label: "Aguardando o dia da encomenda…",
      advance_block_reason: "Encomenda para uma data futura. O preparo abre no dia combinado.",
      actions: [
        {
          ref: "advance", label: "Iniciar preparo", enabled: false,
          reason: "Encomenda para uma data futura.", priority: "primary",
          kind: "mutation", href: "", method: "POST", payload_schema: {},
          idempotency: "required", confirmation: {},
        },
      ],
    });
    const advance = cardAffordances(blocked).find((a) => a.ref === "advance");
    expect(advance?.label).toBe("Aguardando o dia da encomenda");
    expect(advance?.disabled).toBe(true);
  });
});

describe("matchesQuery", () => {
  it("matches on ref, customer and items; empty query matches all", () => {
    const c = card();
    expect(matchesQuery(c, "")).toBe(true);
    expect(matchesQuery(c, "ana")).toBe(true);
    expect(matchesQuery(c, "0007")).toBe(true);
    expect(matchesQuery(c, "café")).toBe(true);
    expect(matchesQuery(c, "pizza")).toBe(false);
  });

  it("finds the order by its final alone — the name the customer's message uses", () => {
    const c = card({ ref: "NB-260925-A47" });
    expect(matchesQuery(c, "A47")).toBe(true);
    expect(matchesQuery(c, "a47")).toBe(true);
    expect(matchesQuery(c, "B12")).toBe(false);
  });

  it("finds the iFood order by its number when the ref was drawn (P2-29)", () => {
    const c = card({ ref: "IFOOD-261013-D09", channel_display_id: "4994" });
    expect(matchesQuery(c, "4994")).toBe(true);
    expect(matchesQuery(c, "4995")).toBe(false);
  });
});

describe("o nome do canal é o do servidor (WP-G09)", () => {
  it("o filtro usa o nome que o cartão traz, sem tabela de nomes na tela", () => {
    const opts = channelOptions([
      card({ channel_ref: "balcao-2", channel_name: "Balcão da praça" }),
      card({ channel_ref: "web", channel_name: "Loja online" }),
    ]);
    expect(opts.map((option) => option.label)).toEqual(["Balcão da praça", "Loja online"]);
  });

  it("a planilha leva o mesmo nome, e pedido sem canal não ganha travessão", () => {
    const rows = [
      { card: card({ channel_ref: "", channel_name: "" }), zoneKey: "prep" as const, zoneTitle: "Em preparo" },
    ];
    const csv = rowsToCsv(rows);
    expect(csv).not.toContain("—");
    expect(csv).toContain("Em preparo;;Ana");
  });
});

describe("channelOptions", () => {
  it("returns distinct channels with counts, sorted by label", () => {
    const opts = channelOptions([
      card({ channel_ref: "web", channel_name: "Loja online" }),
      card({ channel_ref: "web", channel_name: "Loja online" }),
      card({ channel_ref: "ifood", channel_name: "iFood" }),
    ]);
    expect(opts).toEqual([
      { ref: "ifood", label: "iFood", count: 1 },
      { ref: "web", label: "Loja online", count: 2 },
    ]);
  });
});

describe("matchesChannel", () => {
  it("treats empty/all as match-all, else exact", () => {
    const c = card({ channel_ref: "whatsapp", channel_name: "WhatsApp" });
    expect(matchesChannel(c, "")).toBe(true);
    expect(matchesChannel(c, "all")).toBe(true);
    expect(matchesChannel(c, "whatsapp")).toBe(true);
    expect(matchesChannel(c, "web")).toBe(false);
  });
});

describe("sortCards", () => {
  const a = card({
    ref: "A",
    elapsed_seconds: 10,
    created_at_iso: "2026-06-26T08:00:00Z",
  });
  const b = card({
    ref: "B",
    elapsed_seconds: 300,
    created_at_iso: "2026-06-26T07:00:00Z",
  });
  const c = card({
    ref: "C",
    elapsed_seconds: 60,
    created_at_iso: "2026-06-26T09:00:00Z",
  });

  it("arrival keeps input order and does not mutate", () => {
    const input = [a, b, c];
    expect(sortCards(input, "arrival").map((x) => x.ref)).toEqual([
      "A",
      "B",
      "C",
    ]);
    expect(input.map((x) => x.ref)).toEqual(["A", "B", "C"]);
  });
  it("urgency puts the longest-waiting first", () => {
    expect(sortCards([a, b, c], "urgency").map((x) => x.ref)).toEqual([
      "B",
      "C",
      "A",
    ]);
  });
  it("recent puts the newest arrival first", () => {
    expect(sortCards([a, b, c], "recent").map((x) => x.ref)).toEqual([
      "C",
      "A",
      "B",
    ]);
  });
});

describe("triageCards", () => {
  it("composes channel filter + query + sort", () => {
    const rows = [
      card({
        ref: "A",
        channel_ref: "web",
        channel_name: "Loja online",
        customer_name: "Ana",
        elapsed_seconds: 10,
      }),
      card({
        ref: "B",
        channel_ref: "ifood",
        channel_name: "iFood",
        customer_name: "Ana",
        elapsed_seconds: 99,
      }),
      card({
        ref: "C",
        channel_ref: "web",
        channel_name: "Loja online",
        customer_name: "Bia",
        elapsed_seconds: 50,
      }),
    ];
    const out = triageCards(rows, {
      query: "ana",
      channel: "web",
      sort: "urgency",
    });
    expect(out.map((x) => x.ref)).toEqual(["A"]);
  });
});

describe("resolveShortcut", () => {
  it("maps keys to board shortcuts (case-insensitive for letters)", () => {
    expect(resolveShortcut("/")).toBe("focus-search");
    expect(resolveShortcut("r")).toBe("refresh");
    expect(resolveShortcut("R")).toBe("refresh");
    expect(resolveShortcut("v")).toBe("toggle-view");
    expect(resolveShortcut("s")).toBe("cycle-sort");
    expect(resolveShortcut("Escape")).toBe("clear-filters");
    expect(resolveShortcut("x")).toBeNull();
  });
});

describe("nextSort", () => {
  it("cycles arrival → urgency → recent → arrival", () => {
    expect(nextSort("arrival")).toBe("urgency");
    expect(nextSort("urgency")).toBe("recent");
    expect(nextSort("recent")).toBe("arrival");
  });
});

describe("troco da entrega", () => {
  it("o despacho pergunta quando o próximo passo é sair e a loja sugere troco", () => {
    expect(
      dispatchAsksChange(
        card({ next_status: "dispatched", change_out_suggested_q: 2000 }),
      ),
    ).toBe(true);
    expect(
      dispatchAsksChange(
        card({ next_status: "dispatched", change_out_suggested_q: 0 }),
      ),
    ).toBe(false);
    expect(
      dispatchAsksChange(
        card({ next_status: "preparing", change_out_suggested_q: 2000 }),
      ),
    ).toBe(false);
  });
  it("sugere de volta o valor INTEGRAL que saiu — o entregador só leva e traz", () => {
    // A regra da casa é que o entregador nunca fica com troco: ele leva a
    // reserva da gaveta, entrega o troco ao cliente com a nota que recebeu, e
    // devolve tudo que está com ele. Então o que volta é o que saiu.
    //
    // A fórmula antiga era `saiu − troco devido ao cliente`, que presume o
    // oposto (o entregador se ressarce do dinheiro do cliente e retém a
    // diferença). Com ela, cada entrega com troco deixava no livro uma falta do
    // tamanho exato do troco — que na contagem cega vira SOBRA fantasma, e sobra
    // recorrente é esconderijo para falta real.
    expect(
      changeBackSuggestionQ(
        card({ change_out_q: 2500, change_out_suggested_q: 2000 }),
      ),
    ).toBe(2500);
    expect(
      changeBackSuggestionQ(
        card({ change_out_q: 2000, change_out_suggested_q: 2000 }),
      ),
    ).toBe(2000);
    expect(
      changeBackSuggestionQ(
        card({ change_out_q: 0, change_out_suggested_q: 0 }),
      ),
    ).toBe(0);
  });
  it("formata centavos para o campo", () => {
    expect(moneyInput(2000)).toBe("20,00");
    expect(moneyInput(505)).toBe("5,05");
    expect(moneyInput(0)).toBe("0,00");
  });
  it("saída com maquininha nunca entra no lote de avançar: a escolha mora no diálogo", () => {
    const rows = [
      card({
        ref: "A",
        can_advance: true,
        next_status: "dispatched",
        dispatch_needs_machine: true,
      }),
      card({ ref: "B", can_advance: true, next_status: "dispatched" }),
    ];
    expect(bulkableRefs(rows, new Set(["A", "B"]), "advance")).toEqual(["B"]);
  });
  it("oferece 'Maquininha voltou' independentemente do acerto pendente", () => {
    const refs = cardAffordances(
      card({ can_advance: false, equipment_back_pending: true }),
    ).map((a) => a.ref);
    expect(refs).toContain("equipment_back");
    const withSettle = cardAffordances(
      card({
        can_advance: false,
        equipment_back_pending: true,
        can_settle_delivery_cash: true,
      }),
    ).map((a) => a.ref);
    expect(withSettle).toContain("equipment_back");
  });
  it("despacho que pede troco fica fora do lote de avançar", () => {
    const rows = [
      card({
        ref: "A",
        can_advance: true,
        next_status: "dispatched",
        change_out_suggested_q: 2000,
      }),
      card({
        ref: "B",
        can_advance: true,
        next_status: "dispatched",
        change_out_suggested_q: 0,
      }),
    ];
    expect(bulkableRefs(rows, new Set(["A", "B"]), "advance")).toEqual(["B"]);
  });
});

describe("bulkableRefs", () => {
  const rows = [
    card({ ref: "A", can_confirm: true, can_advance: false }),
    card({ ref: "B", can_confirm: false, can_advance: true }),
    card({ ref: "C", can_confirm: true, can_advance: false }),
  ];
  it("returns selected refs eligible for confirm", () => {
    expect(bulkableRefs(rows, new Set(["A", "B"]), "confirm")).toEqual(["A"]);
  });
  it("returns selected refs eligible for advance", () => {
    expect(bulkableRefs(rows, new Set(["A", "B", "C"]), "advance")).toEqual([
      "B",
    ]);
  });
  it("ignores unselected cards", () => {
    expect(bulkableRefs(rows, new Set(["C"]), "confirm")).toEqual(["C"]);
    expect(bulkableRefs(rows, new Set(), "confirm")).toEqual([]);
  });
});

describe("rowsToCsv", () => {
  it("writes a header + one row per card, escaping quotes", () => {
    const rows = [
      {
        card: card({
          ref: "A",
          customer_name: 'Ana "Bela"',
          assigned_operator: "Léo",
        }),
        zoneKey: "intake" as const,
        zoneTitle: "Entrada",
      },
    ];
    const csv = rowsToCsv(rows);
    const [header, line] = csv.split("\n");
    expect(header).toContain("Código");
    expect(header).toContain("Atendente");
    expect(line!.split(";")[0]).toBe("A");
    expect(line).toContain('"Ana ""Bela"""'); // doubled quotes
    expect(line).toContain(";Léo");
  });
  it("is just a header when there are no rows", () => {
    expect(rowsToCsv([]).split("\n")).toHaveLength(1);
  });
  // A planilha em português lê a vírgula como decimal: o separador é ponto e vírgula,
  // e a marca de ordem de bytes abre o UTF-8 com acento certo (o escritor do kit,
  // `readingCsvText`, o mesmo do "Exportar CSV deste painel").
  it("sai como a planilha em português lê: ';' entre colunas, vírgula no valor, BOM", () => {
    const csv = rowsToCsv([
      {
        card: card({ ref: "A", total_display: "R$ 1.234,50" }),
        zoneKey: "intake" as const,
        zoneTitle: "Entrada",
      },
    ]);
    expect(csv.startsWith("﻿")).toBe(true);
    const [header, line] = csv.slice(1).split("\n");
    expect(header).toBe(
      "Código;Situação;Canal;Cliente;Itens;Total;Tempo;Atendente",
    );
    expect(line!.split(";")).toHaveLength(8);
    expect(line).toContain(";R$ 1.234,50;");
  });
});

describe("flattenZones", () => {
  it("flattens zones preserving order and tagging the zone", () => {
    const zones = zonesView({
      intake: [card({ ref: "A", status: "new" })],
      preparing_count: 1,
      prep: [card({ ref: "B" })],
      expedition_pickup: [card({ ref: "C", status: "ready" })],
      expedition_delivery: [],
      expedition_delivery_transit: [],
      expedition_delivery_count: 0,
      expedition_count: 1,
      total_count: 3,
    });
    const flat = flattenZones(zones);
    expect(flat.map((r) => r.card.ref)).toEqual(["A", "B", "C"]);
    expect(flat.map((r) => r.zoneKey)).toEqual([
      "intake",
      "prep",
      "expedition",
    ]);
  });
});

describe("fulfillment axis", () => {
  it("matchesFulfillment: 'all' passa tudo; senão bate o tipo", () => {
    const del = card({ fulfillment_type: "delivery" });
    const pick = card({ fulfillment_type: "pickup" });
    expect(matchesFulfillment(del, "all")).toBe(true);
    expect(matchesFulfillment(del, "delivery")).toBe(true);
    expect(matchesFulfillment(del, "pickup")).toBe(false);
    expect(matchesFulfillment(pick, "pickup")).toBe(true);
  });
  it("fulfillmentCounts conta entrega vs retirada", () => {
    const cards = [
      card({ fulfillment_type: "delivery" }),
      card({ fulfillment_type: "delivery" }),
      card({ fulfillment_type: "pickup" }),
    ];
    expect(fulfillmentCounts(cards)).toEqual({ delivery: 2, pickup: 1 });
  });
});

describe("elapsedLabel — dias", () => {
  it("cap em dias em vez de horas gigantes", () => {
    expect(elapsedLabel(3600 * 25)).toBe("1d 1h");
    expect(elapsedLabel(3600 * 24 * 4 + 3600 * 23)).toBe("4d 23h");
    expect(elapsedLabel(3600 * 48)).toBe("2d");
  });
});

describe("confirmationRemainingLabel", () => {
  it("empty when no deadline", () => {
    expect(confirmationRemainingLabel("", Date.now())).toBe("");
    expect(confirmationRemainingLabel("not-a-date", Date.now())).toBe("");
  });
  it("formats M:SS remaining", () => {
    const now = Date.parse("2026-07-04T12:00:00Z");
    expect(confirmationRemainingLabel("2026-07-04T12:02:34Z", now)).toBe(
      "2:34",
    );
    expect(confirmationRemainingLabel("2026-07-04T12:00:09Z", now)).toBe(
      "0:09",
    );
  });
  it("clamps to 0:00 once past", () => {
    const now = Date.parse("2026-07-04T12:05:00Z");
    expect(confirmationRemainingLabel("2026-07-04T12:00:00Z", now)).toBe(
      "0:00",
    );
  });
  // Beta 06/11 (F8, PIXEXP-11, SMS-18): o aceite que vence 5 ou 60 min depois
  // da abertura saía "cancela sozinho em 252:11". M:SS só na última hora.
  it("de uma hora para cima, horas e minutos, nunca minutos:segundos", () => {
    const now = Date.parse("2026-11-06T05:17:49Z");
    expect(confirmationRemainingLabel("2026-11-06T09:30:00Z", now)).toBe(
      "4h12",
    );
    expect(confirmationRemainingLabel("2026-11-06T06:17:49Z", now)).toBe(
      "1h00",
    );
    expect(confirmationRemainingLabel("2026-11-06T06:17:48Z", now)).toBe(
      "59:59",
    );
  });
  it("prazo de dias diz os dias", () => {
    const now = Date.parse("2026-11-06T05:00:00Z");
    expect(confirmationRemainingLabel("2026-11-07T09:30:00Z", now)).toBe(
      "28h30",
    );
    expect(confirmationRemainingLabel("2026-11-09T06:00:00Z", now)).toBe(
      "3 dias",
    );
  });
});

describe("realtimeIndicator — honestidade do tempo-real", () => {
  it("'live' acende a bolinha verde e diz 'Ao vivo'", () => {
    const v = realtimeIndicator("live");
    expect(v.live).toBe(true);
    expect(v.label).toBe("Ao vivo");
    expect(v.dotClass).toBe("bg-success");
  });

  it("'connecting' e 'polling' NUNCA são 'live' (a bolinha não mente)", () => {
    expect(realtimeIndicator("connecting").live).toBe(false);
    expect(realtimeIndicator("connecting").dotClass).not.toContain("green");
    const polling = realtimeIndicator("polling");
    expect(polling.live).toBe(false);
    expect(polling.label).toBe("Atualiza sozinho a cada 30 s"); // ainda atualiza, mas não em tempo real
    expect(polling.dotClass).not.toContain("green");
  });
});

describe("aviso de pedido tratável — nasce da projection canônica", () => {
  const queue = (cards: OrderCardProjection[]): TwoZoneQueueProjection => ({
    intake: cards,
    preparing_count: 0,
    prep: [],
    expedition_pickup: [],
    expedition_delivery: [],
    expedition_delivery_transit: [],
    expedition_delivery_count: 0,
    expedition_count: 0,
    total_count: cards.length,
    service_day: "2026-09-16",
    service_day_ends_at: "2026-09-17T00:00:00-03:00",
    preorders: [],
    preorders_count: 0,
    ifood_negotiation_orders: [],
  });

  it("pedido bloqueado por pagamento não é tratável", () => {
    const waiting = card({
      ref: "PIX-1",
      can_confirm: false,
      can_advance: false,
      payment_pending: true,
    });
    expect([...treatableOrderRefs(queue([waiting]))]).toEqual([]);
  });

  it("avisa quando o refresh mostra que o pagamento liberou a ação", () => {
    const before = queue([
      card({ ref: "PIX-1", can_confirm: false, can_advance: false }),
    ]);
    const after = queue([
      card({ ref: "PIX-1", can_confirm: false, can_advance: true, attention: "dispatch" }),
    ]);
    expect(newlyTreatableOrderRefs(before, after)).toEqual(["PIX-1"]);
  });

  // Decisão do dono (21/11/2026, #2758 item 3): o som segue o "Precisa de você" da Fila,
  // que o servidor decide (`attention`), e não mais o gesto disponível na tela.
  it("o som segue o Precisa de você: toca o que pede alguém, cala o que só anda", () => {
    const cozinhaTrabalhando = card({ ref: "PREP-1", status: "preparing", can_advance: true, attention: "" });
    const semEstoque = card({ ref: "NEW-1", can_confirm: false, can_advance: false, attention: "blocked" });
    const negociacao = card({ ref: "IFD-1", can_confirm: false, can_advance: false, attention: "negotiation" });
    const promessa = card({ ref: "RISK-1", can_confirm: false, can_advance: false, attention: "promise" });
    const refs = [...treatableOrderRefs(queue([cozinhaTrabalhando, semEstoque, negociacao, promessa]))];
    expect(refs).toEqual(["NEW-1", "IFD-1", "RISK-1"]);
  });

  it("created sem mudança real de tratabilidade não produz aviso", () => {
    const before = queue([
      card({ ref: "PIX-1", can_confirm: false, can_advance: false }),
    ]);
    const after = queue([
      card({ ref: "PIX-1", can_confirm: false, can_advance: false }),
    ]);
    expect(newlyTreatableOrderRefs(before, after)).toEqual([]);
  });

  it("encomenda com a promessa em risco toca na lista de Encomendas, uma vez por fato", () => {
    const risky = card({ ref: "PRE-1", is_preorder: true, attention: "promise" });
    const list = { ...queue([]), preorders: [risky, card({ ref: "PRE-2", is_preorder: true, attention: "" })] };
    expect([...treatableOrderRefs(list)]).toEqual(["PRE-1"]);
    const keys = [...treatableAttentionKeys(list).keys()];
    // Quem aceitou o pedido hoje já viu o ref: o risco que chega depois é outro fato.
    expect(keys).toHaveLength(1);
    expect(keys).not.toContain("PRE-1");
    expect(attentionKeyRef(keys[0]!)).toBe("PRE-1");
    // O mesmo fato, a mesma chave, quando a encomenda entra no fluxo do dia.
    expect([...treatableAttentionKeys({ ...queue([]), prep: [risky] }).keys()]).toEqual(keys);
  });

  it("a negociação e o aceite que não chegou ao iFood tocam mesmo no pedido que já foi ouvido", () => {
    const keysOf = (over: Partial<OrderCardProjection>) =>
      [...treatableAttentionKeys(queue([card({ ref: "IFD-1", status: "preparing", ...over })])).keys()];
    const first = keysOf({ attention: "negotiation", attention_since_iso: "2026-12-28T10:00:00-03:00" });
    const second = keysOf({ attention: "negotiation", attention_since_iso: "2026-12-28T15:00:00-03:00" });
    const accept = keysOf({ attention: "ifood_accept", attention_since_iso: "2026-12-28T10:00:00-03:00" });
    // Quem aceitou o pedido já ouviu "IFD-1"; cada negociação aberta é outro fato.
    expect(new Set(["IFD-1", ...first, ...second, ...accept]).size).toBe(4);
    for (const key of [...first, ...second, ...accept]) expect(attentionKeyRef(key)).toBe("IFD-1");
  });

  it("Ver acha o pedido na zona dele ou na lista de Encomendas, que não é zona", () => {
    const [today, future] = [card({ ref: "HOJE-1" }), card({ ref: "PRE-1", is_preorder: true })];
    const boardZones = [{ key: "prep" as const, cards: [today] }];
    const groups = [{ cards: [future] }];
    expect(attentionCard(boardZones, groups, "HOJE-1")).toEqual({ zone: "prep", card: today });
    expect(attentionCard(boardZones, groups, "PRE-1")).toEqual({ zone: null, card: future });
    expect(attentionCard(boardZones, groups, "SAIU-1")).toBeNull();
  });

  it("encomenda futura não toca agora e toca quando entra no fluxo do dia", () => {
    const scheduled = card({
      ref: "PRE-1",
      can_confirm: true,
      can_advance: true,
      is_preorder: true,
      attention: "confirm",
    });
    const before = {
      ...queue([]),
      preorders: [scheduled],
      preorders_count: 1,
      total_count: 1,
    };
    expect([...treatableOrderRefs(before)]).toEqual([]);

    const due = {
      ...queue([card({ ...scheduled, is_preorder: false })]),
      total_count: 1,
    };
    expect(newlyTreatableOrderRefs(before, due)).toEqual(["PRE-1"]);
  });
});

describe("appendTag — tags de nota da cozinha (anexa)", () => {
  it("nota vazia → só a tag", () => {
    expect(appendTag("", "Bem assado")).toBe("Bem assado");
    expect(appendTag("   ", "Sem cebola")).toBe("Sem cebola");
  });

  it("anexa preservando o texto livre, separado por vírgula", () => {
    expect(appendTag("Cliente alérgico", "Sem cebola")).toBe(
      "Cliente alérgico, Sem cebola",
    );
  });

  it("acumula várias tags", () => {
    let n = "";
    n = appendTag(n, "Bem assado");
    n = appendTag(n, "Sem cebola");
    n = appendTag(n, "Cortar ao meio");
    expect(n).toBe("Bem assado, Sem cebola, Cortar ao meio");
  });

  it("idempotente: não duplica uma tag já presente (case-insensitive)", () => {
    expect(appendTag("Bem assado", "Bem assado")).toBe("Bem assado");
    expect(appendTag("bem assado, Sem cebola", "Bem Assado")).toBe(
      "bem assado, Sem cebola",
    );
  });

  it("tag vazia é no-op (retorna a nota aparada)", () => {
    expect(appendTag("Sem cebola", "  ")).toBe("Sem cebola");
  });
});

// O bloco "quem é este cliente" é feito de dados que faltam com frequência:
// cliente sem insight não tem ticket nem favorito, cliente novo não tem
// recência. O vazio precisa DESAPARECER, não virar pontuação.
describe("joinFacts", () => {
  it("junta os fatos que existem com ' · '", () => {
    expect(joinFacts("12 pedidos", "última compra há 12 dias")).toBe(
      "12 pedidos · última compra há 12 dias",
    );
  });

  it("um fato só: nenhum separador órfão", () => {
    expect(joinFacts("", "última compra há 3 meses")).toBe(
      "última compra há 3 meses",
    );
    expect(joinFacts("Primeira compra", "")).toBe("Primeira compra");
  });

  it("nada a dizer devolve string vazia (a linha some da tela)", () => {
    expect(joinFacts("", "", undefined, null)).toBe("");
  });

  it("branco só não conta como fato", () => {
    expect(joinFacts("   ", "R$ 42,00")).toBe("R$ 42,00");
  });
});

it("acerto no card exige Action autorizada e preserva o motivo de bloqueio", () => {
  const blocked = {
    ...fixtureActions({ can_confirm: true })[0]!,
    ref: "settle-delivery-cash",
    enabled: false,
    reason: "Confira o caixa.",
  };
  expect(
    cardAffordances(
      card({ can_settle_delivery_cash: true, actions: [blocked] }),
    ).find((item) => item.ref === "settle_cash"),
  ).toMatchObject({ disabled: true, reason: "Confira o caixa." });
  expect(
    cardAffordances(card({ can_settle_delivery_cash: true, actions: [] })).find(
      (item) => item.ref === "settle_cash",
    )?.disabled,
  ).toBe(true);
  expect(
    cardAffordances(
      card({
        can_settle_delivery_cash: true,
        actions: [{ ...blocked, enabled: true, reason: "" }],
      }),
    ).find((item) => item.ref === "settle_cash")?.disabled,
  ).toBe(false);
});

describe("situationAfterContinua: a situação depois de “<REF> continua” (dono, 09/10/2026)", () => {
  it("desce só a inicial do rótulo da projeção", () => {
    expect(situationAfterContinua("Novo")).toBe("novo");
    expect(situationAfterContinua("Em preparo")).toBe("em preparo");
    expect(situationAfterContinua("Pronto")).toBe("pronto");
  });
  it("“Saiu para entrega” é verbo: entra como o nome do estado, entre aspas, sem apelido", () => {
    expect(situationAfterContinua("Saiu para entrega")).toBe(
      "em “Saiu para entrega”",
    );
  });
  it("sem rótulo, sem situação", () => {
    expect(situationAfterContinua("")).toBe("");
    expect(situationAfterContinua(undefined)).toBe("");
  });
});

describe("maquininhas na rua", () => {
  it("conta no rótulo e diz com qual pedido cada uma está", () => {
    expect(equipmentOutLabel(1)).toBe("1 maquininha na rua");
    expect(equipmentOutLabel(2)).toBe("2 maquininhas na rua");
    expect(
      equipmentOutLine({
        order_ref: "WEB-A47",
        customer_name: "Maria",
        out_at: "2026-10-28T17:20:00Z",
        shared_with: [],
      }),
    ).toBe("Pedido A47 · Maria · saiu às 14h20");
    expect(
      equipmentOutLine({
        order_ref: "WEB-A47",
        customer_name: "",
        out_at: "",
        shared_with: [],
      }),
    ).toBe("Pedido A47");
    // A maquininha da corrida com várias paradas: todos os pedidos dela.
    expect(
      equipmentOutLine({
        order_ref: "WEB-A47",
        customer_name: "Maria",
        out_at: "",
        shared_with: ["WEB-B12", "WEB-C03"],
      }),
    ).toBe("Pedidos A47, B12 e C03 · Maria");
  });
});

describe("uma corrida para várias entregas", () => {
  it("o Painel leva às Entregas dizendo quantas a casa sugere", () => {
    expect(MAX_RIDE_STOPS).toBe(4);
    expect(buildRidesLabel(0)).toBe("Montar corridas");
    expect(buildRidesLabel(1)).toBe("Montar corridas (1 sugerida)");
    expect(buildRidesLabel(2)).toBe("Montar corridas (2 sugeridas)");
  });
});

// Prontos em duas partes (dono, 13/11/2026): "A coletar" e "Saiu para entrega".
describe("exitRows", () => {
  it("o que espera no balcão primeiro, o que está na rua depois, um rótulo por parte", async () => {
    const { exitRows } = await import("../app/presentation/board");
    const rows = exitRows([
      { ref: "R1", status: "dispatched" },
      { ref: "B1", status: "ready" },
      { ref: "B2", status: "ready" },
      { ref: "R2", status: "dispatched" },
    ] as never);
    expect(rows.map((r) => [r.card.ref, r.heading])).toEqual([
      ["B1", "A coletar"],
      ["B2", ""],
      ["R1", "Saiu para entrega"],
      ["R2", ""],
    ]);
    expect(exitRows([{ ref: "R1", status: "dispatched" }] as never)[0]!.heading).toBe("Saiu para entrega");
  });
});
