// Pedido aceito e parado além da meta da etapa toca de novo no Gestor (DEV-2026-1383).
// O som só contava o aceite: o pedido que passava da meta de iniciar, de preparar, de
// entregar no balcão ou de sair para a entrega ficava vermelho na Fila, mudo. O atraso
// é um fato novo do mesmo pedido: toca uma vez, e o Visto o cala como os outros.
import { describe, expect, it } from "vitest";

import { gestorAttentionDecision } from "../app/composables/useOrdersBoard";
import { attentionKeyRef } from "../app/presentation/board";
import type { TwoZoneQueueProjection } from "../app/types/orders";

const NOW = Date.parse("2026-12-17T15:00:00-03:00");
const DAY = "2026-12-17";

function minutesAgo(minutes: number): string {
  return new Date(NOW - minutes * 60_000).toISOString();
}

function queueWith(card: Record<string, unknown>): TwoZoneQueueProjection {
  return {
    intake: [],
    preparing_count: 1,
    prep: [card as never],
    expedition_pickup: [],
    expedition_delivery: [],
    expedition_delivery_transit: [],
    expedition_delivery_count: 0,
    expedition_count: 0,
    total_count: 1,
    service_day: DAY,
    service_day_ends_at: "2026-12-18T00:00:00-03:00",
  };
}

const inStation = (since: number) =>
  queueWith({
    ref: "WEB-9",
    status: "preparing",
    attention: "station",
    attention_since_iso: minutesAgo(since),
    goal_minutes: 15,
    goal_label: "meta 15 min",
  });

describe("Gestor: atraso depois do aceite toca", () => {
  it("o pedido já visto que passa da meta da etapa toca de novo, pelo mesmo pedido", () => {
    const decision = gestorAttentionDecision(
      inStation(20),
      new Set(["WEB-9"]),
      "",
      DAY,
      NOW,
    );
    expect(decision.firstUnseen).not.toBe("");
    expect(decision.firstUnseen).not.toBe("WEB-9");
    expect(attentionKeyRef(decision.firstUnseen)).toBe("WEB-9");
  });

  it("dentro da meta não toca de novo", () => {
    const decision = gestorAttentionDecision(
      inStation(10),
      new Set(["WEB-9"]),
      "",
      DAY,
      NOW,
    );
    expect(decision.firstUnseen).toBe("");
  });

  it("o atraso já visto não toca outra vez", () => {
    const late = gestorAttentionDecision(
      inStation(20),
      new Set(["WEB-9"]),
      "",
      DAY,
      NOW,
    );
    expect(late.firstUnseen).not.toBe("");
    const seen = new Set(["WEB-9", late.firstUnseen]);
    const later = gestorAttentionDecision(
      inStation(20),
      seen,
      "",
      DAY,
      NOW + 5 * 60_000,
    );
    expect(later.firstUnseen).toBe("");
    expect(later.shouldStop).toBe(true);
  });

  it.each(["start", "mark_ready", "handoff", "dispatch", "courier_back", "settle"])(
    "vale para a etapa %s",
    (attention) => {
      const queue = queueWith({
        ref: "WEB-10",
        status: "accepted",
        attention,
        attention_since_iso: minutesAgo(40),
        goal_minutes: 30,
        goal_label: "meta 30 min",
      });
      const decision = gestorAttentionDecision(
        queue,
        new Set(["WEB-10"]),
        "",
        DAY,
        NOW,
      );
      expect(attentionKeyRef(decision.firstUnseen)).toBe("WEB-10");
    },
  );

  it("o pedido novo não ganha segundo toque: o aceite tem prazo e aviso próprios", () => {
    const queue = queueWith({
      ref: "WEB-11",
      status: "new",
      attention: "confirm",
      attention_since_iso: minutesAgo(20),
      goal_minutes: 5,
      goal_label: "meta 5 min",
    });
    const decision = gestorAttentionDecision(
      queue,
      new Set(["WEB-11"]),
      "",
      DAY,
      NOW,
    );
    expect(decision.firstUnseen).toBe("");
  });
});
