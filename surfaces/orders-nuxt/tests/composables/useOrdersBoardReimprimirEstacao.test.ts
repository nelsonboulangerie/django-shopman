// O "Reimprimir" da estação sem tela no Gestor vai pela intenção (DEV-2026-1387).
// Antes saía por `$fetch` cru ao caminho da Saída da Cozinha, sem chave: a resposta
// perdida virava um segundo toque às cegas e um segundo papel na bancada. Agora vai
// pela porta das outras ações do cartão (`useOrderIntention`): o caminho do pedido,
// a `Idempotency-Key` e o que a tela leu; o toque repetido leva a mesma chave.
import { ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useOrdersBoard } from "../../app/composables/useOrdersBoard";
import type { TwoZoneQueueProjection } from "../../app/types/orders";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 1 } }) }));

const CARD = {
  ref: "WEB-8",
  status: "preparing",
  kitchen: { order_pk: 88, stations: [], missing_label: "" },
  actions: [
    {
      ref: "station-reprint", label: "Reimprimir", enabled: true, reason: "", priority: "secondary",
      kind: "mutation", href: "", method: "POST", idempotency: "required", confirmation: {},
      payload_schema: { expected_actor_id: 1, base_revision: "lido" },
    },
  ],
};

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
    service_day: "2026-12-17",
    service_day_ends_at: "2026-12-18T00:00:00-03:00",
  };
}

const posts = () =>
  env.fetchMock.mock.calls.filter(([, opts]) => opts?.method === "POST");

describe("Gestor: o Reimprimir da estação com chave de idempotência", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = { queue: queueWith(CARD) };
  });

  it("vai ao pedido com a chave, a estação e o que a tela leu", async () => {
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
    const board = useOrdersBoard();
    expect(await board.reprintStation("WEB-8", "lanches")).toBe(true);
    const [path, opts] = posts()[0]!;
    expect(String(path)).toBe("/api/v1/backstage/orders/WEB-8/station-reprint/");
    expect(opts.headers?.["Idempotency-Key"]).toBeTruthy();
    expect(opts.body).toMatchObject({ station_ref: "lanches", base_revision: "lido", expected_actor_id: 1 });
  });

  it("a resposta perdida não vira outro papel: o toque repetido leva a mesma chave", async () => {
    env.fetchMock
      .mockRejectedValueOnce(new Error("rede caiu"))
      .mockResolvedValueOnce({ outcome: "unknown" })
      .mockResolvedValueOnce({ outcome: "applied", replayed: true });
    const board = useOrdersBoard();
    expect(await board.reprintStation("WEB-8", "lanches")).toBe(false);
    expect(await board.reprintStation("WEB-8", "lanches")).toBe(true);
    const [first, second] = posts();
    expect(second).toBeDefined();
    expect(first![1].headers?.["Idempotency-Key"]).toBeTruthy();
    expect(second![1].headers?.["Idempotency-Key"]).toBe(first![1].headers?.["Idempotency-Key"]);
  });
});
