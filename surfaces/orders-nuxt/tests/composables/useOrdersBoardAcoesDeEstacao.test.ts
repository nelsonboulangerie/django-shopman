// As ações de estação e o dispensar do lembrete no Gestor vão pela intenção (DEV-2026-1382).
// Antes saíam por `$fetch` cru, sem chave de idempotência: a resposta perdida virava um
// segundo toque às cegas. Agora seguem a porta das outras ações do cartão
// (`useOrderIntention`): o caminho do pedido, a `Idempotency-Key` e o que a tela leu.
import { ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useOrdersBoard } from "../../app/composables/useOrdersBoard";
import type { TwoZoneQueueProjection } from "../../app/types/orders";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 1 } }) }));

const intention = (ref_: string) => ({
  ref: ref_, label: ref_, enabled: true, reason: "", priority: "secondary", kind: "mutation", href: "",
  method: "POST", payload_schema: { expected_actor_id: 1, base_revision: "lido" }, idempotency: "required",
  confirmation: {},
});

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

const CARD = {
  ref: "WEB-7",
  status: "preparing",
  kitchen: { order_pk: 77, stations: [], missing_label: "" },
  actions: ["station-ready", "station-recall", "courier-reminder-dismiss"].map(intention),
};

function sent() {
  const [path, opts] = env.fetchMock.mock.calls[0]!;
  return { path: String(path), opts };
}

describe("Gestor: ações de estação e lembrete com chave de idempotência", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = { queue: queueWith(CARD) };
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
  });

  it("o Pronto da estação sem tela vai ao pedido com a chave e o que a tela leu", async () => {
    const board = useOrdersBoard();
    expect(await board.markStationReady("WEB-7", "lanches")).toBe(true);
    const { path, opts } = sent();
    expect(path).toBe("/api/v1/backstage/orders/WEB-7/station-ready/");
    expect(opts.headers?.["Idempotency-Key"]).toBeTruthy();
    expect(opts.body).toMatchObject({ station_ref: "lanches", base_revision: "lido", expected_actor_id: 1 });
  });

  it("o Voltar para a estação vai ao pedido com a chave e o ticket", async () => {
    const board = useOrdersBoard();
    expect(await board.recallStation("WEB-7", 501)).toBe(true);
    const { path, opts } = sent();
    expect(path).toBe("/api/v1/backstage/orders/WEB-7/station-recall/");
    expect(opts.headers?.["Idempotency-Key"]).toBeTruthy();
    expect(opts.body).toMatchObject({ ticket_pk: 501, base_revision: "lido" });
  });

  it("o Dispensar do lembrete vai com a chave", async () => {
    const board = useOrdersBoard();
    expect(await board.dismissCourierReminder("WEB-7")).toBe(true);
    const { path, opts } = sent();
    expect(path).toBe("/api/v1/backstage/orders/WEB-7/courier-reminder-dismiss/");
    expect(opts.headers?.["Idempotency-Key"]).toBeTruthy();
  });
});
