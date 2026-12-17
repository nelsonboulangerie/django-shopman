// O pedido de depois do aceite parado além da meta (DEV-2026-1383): o que a tela diz,
// quais cartões contam e quando a régua roda de novo.
import { describe, expect, it } from "vitest";

import {
  nextStageLateAt,
  stageLateMessage,
  stageLateOrders,
} from "../app/presentation/board";
import type { TwoZoneQueueProjection } from "../app/types/orders";

const NOW = Date.parse("2026-12-17T15:00:00-03:00");
const ago = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();

function queueWith(
  ...cards: Record<string, unknown>[]
): TwoZoneQueueProjection {
  return {
    intake: [],
    preparing_count: cards.length,
    prep: cards as never[],
    expedition_pickup: [],
    expedition_delivery: [],
    expedition_delivery_transit: [],
    expedition_delivery_count: 0,
    expedition_count: 0,
    total_count: cards.length,
    service_day: "2026-12-17",
    service_day_ends_at: "2026-12-18T00:00:00-03:00",
  };
}
const card = (ref: string, attention: string, since: number, goal = 15) => ({
  ref,
  status: "preparing",
  attention,
  attention_since_iso: ago(since),
  goal_minutes: goal,
  goal_label: `meta ${goal} min`,
});

describe("atraso depois do aceite", () => {
  it("diz o que houve, o efeito e o gesto, sem travessão", () => {
    const message = stageLateMessage(card("WEB-9", "station", 20));
    expect(message).toContain("passou do prazo de preparo (meta 15 min)");
    expect(message).toMatch(/Marque o pronto da estação\.$/);
    for (const attention of [
      "start",
      "station",
      "mark_ready",
      "handoff",
      "dispatch",
      "courier_back",
      "settle",
    ])
      expect(stageLateMessage(card("WEB-9", attention, 20))).not.toMatch(
        /[—–]/,
      );
  });

  it("no balcão diz a meta em minutos", () => {
    const counter = {
      ...card("WEB-3", "handoff", 20, 10),
      goal_label: "no balcão",
    };
    expect(stageLateMessage(counter)).toContain("(meta 10 min)");
  });

  it("conta só quem passou da meta numa etapa de depois do aceite", () => {
    const queue = queueWith(
      card("A-1", "station", 20),
      card("A-2", "station", 5),
      card("A-3", "confirm", 30, 5),
      card("A-4", "promise", 30, 5),
    );
    expect(stageLateOrders(queue, NOW).map((item) => item.ref)).toEqual([
      "A-1",
    ]);
  });

  it("a régua roda de novo no instante em que o próximo passa da meta", () => {
    const queue = queueWith(
      card("A-1", "station", 20),
      card("A-2", "station", 5),
      card("A-5", "handoff", 1, 10),
    );
    expect(nextStageLateAt(queue, NOW)).toBe(NOW + 9 * 60_000);
    expect(
      nextStageLateAt(queueWith(card("A-1", "station", 20)), NOW),
    ).toBeNull();
  });
});
