// UX-G3 (SUITE-UX §15: uma Saída só, no Gestor). O que a Saída da Cozinha fazia e
// o cartão do Gestor passa a fazer: progresso por estação, "Pronto de Lanches" da
// estação sem tela, "Voltar para…" no menu do pedido pronto, controles na densidade
// canônica do Nuxt UI e o cartão de quem só expede (sem detalhe nem "Atender").
import { describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";
import { mount } from "@vue/test-utils";

import OrderCard from "../../app/components/OrderCard.vue";
import {
  kitchenChips,
  kitchenChipView,
  kitchenRecallOptions,
} from "../../app/presentation/kitchen";
import type {
  KitchenProgressProjection,
  KitchenStationProjection,
} from "../../app/generated/ordersContract";
import type { OrderCardProjection } from "../../app/types/orders";

vi.stubGlobal("computed", computed);
vi.stubGlobal("useNowTick", () => ref(Date.parse("2026-10-03T15:00:00Z")));

function station(
  over: Partial<KitchenStationProjection> = {},
): KitchenStationProjection {
  return {
    station_ref: "cafes",
    station_name: "Cafés",
    prints: false,
    state: "in_progress",
    state_label: "em preparo",
    paper_label: "",
    paper_failed: false,
    paper_uncertain: false,
    cancelled_items: 0,
    can_mark_ready: false,
    can_reprint: false,
    recall_ticket_pk: null,
    ...over,
  };
}

function kitchen(
  stations: KitchenStationProjection[],
  missing_label = "",
): KitchenProgressProjection {
  return { order_pk: 42, stations, missing_label };
}

function card(over: Partial<OrderCardProjection> = {}): OrderCardProjection {
  return {
    ref: "WEB-20261003-A47",
    status: "preparing",
    status_label: "Em preparo",
    channel_ref: "web",
    channel_name: "Loja online",
    channel_icon: "language",
    customer_name: "Ana",
    created_at_iso: "",
    server_now_iso: "",
    elapsed_seconds: 600,
    timer_class: "timer-ok",
    items_summary: "2× Pão",
    items_count: 2,
    total_display: "R$ 15,00",
    fulfillment_label: "Retirada",
    fulfillment_type: "pickup",
    delivery_address: "",
    can_confirm: false,
    can_advance: false,
    next_status: "",
    payment_method: "cash",
    payment_method_label: "Dinheiro",
    ifood_cancellation_notice: "",
    ifood_schedule_label: "",
    ifood_remote_ahead_label: "",
    ifood_negotiations: [],
    payment_status: "captured",
    payment_pending: false,
    can_settle_delivery_cash: false,
    fiscal_status: "",
    has_customer_note: false,
    is_gift: false,
    gift_has_recipient: false,
    assigned_operator: "",
    awaiting_work_orders: [],
    confirmation_deadline_iso: "",
    confirmation_action: "",
    actions: [],
    undo: null,
    kitchen: null,
    ...over,
  } as OrderCardProjection;
}

const stubs = {
  Icon: true,
  NuxtLink: { template: "<a data-link><slot /></a>" },
};
const mountCard = (
  c: OrderCardProjection,
  props: Record<string, unknown> = {},
) => mount(OrderCard, { props: { card: c, ...props }, global: { stubs } });

describe("kitchen presentation", () => {
  it("estação sem tela com papel na bancada: o horário do papel e o Pronto", () => {
    const view = kitchenChipView(
      station({
        station_ref: "lanches",
        station_name: "Lanches",
        prints: true,
        state: "pending",
        state_label: "na fila",
        paper_label: "impresso às 10:42",
        can_mark_ready: true,
      }),
    );
    expect(view).toMatchObject({
      station: "Lanches",
      detail: "impresso às 10:42",
      tone: "waiting",
      canMarkReady: true,
    });
  });

  it("papel que não saiu: alerta, sem travessão", () => {
    const view = kitchenChipView(
      station({
        prints: true,
        paper_failed: true,
        paper_label: "não imprimiu",
        can_mark_ready: true,
      }),
    );
    expect(view.tone).toBe("alert");
    expect(view.detail).toBe("não imprimiu: avise a estação");
    expect(view.detail).not.toContain("—");
  });

  it("papel incerto: diz que não se sabe e pede para conferir na bancada", () => {
    const view = kitchenChipView(
      station({
        prints: true,
        paper_failed: true,
        paper_uncertain: true,
        paper_label: "não se sabe se imprimiu",
        can_mark_ready: true,
      }),
    );
    expect(view.tone).toBe("alert");
    expect(view.detail).toBe("não se sabe se imprimiu: confira na bancada");
  });

  it("estação de tela não oferece Pronto (dá baixa sozinha)", () => {
    expect(
      kitchenChipView(station({ can_mark_ready: true })).canMarkReady,
    ).toBe(false);
  });

  it("itens cancelados por extenso", () => {
    expect(kitchenChipView(station({ cancelled_items: 2 })).cancelledNote).toBe(
      "2 itens cancelados",
    );
  });

  it("todas prontas: sem chips (a coluna já diz), e o recall vai para o menu", () => {
    const done = kitchen([
      station({ state: "done", state_label: "pronto", recall_ticket_pk: 7 }),
    ]);
    expect(kitchenChips(done)).toEqual([]);
    expect(kitchenRecallOptions(done)).toEqual([
      { ticketPk: 7, stationRef: "cafes", label: "Voltar para Cafés" },
    ]);
  });
});

describe("OrderCard: a Cozinha no cartão", () => {
  it("Preparo: diz quem falta e dá o Pronto da estação sem tela", async () => {
    const wrapper = mountCard(
      card({
        kitchen: kitchen(
          [
            station({
              station_ref: "lanches",
              station_name: "Lanches",
              prints: true,
              state: "pending",
              state_label: "na fila",
              can_mark_ready: true,
            }),
            station(),
          ],
          "Faltam Cafés e Lanches",
        ),
      }),
    );
    // Sem barra (dono, 02/11/2026): o lugar do botão diz quem falta.
    expect(wrapper.find("[data-kitchen-station]").exists()).toBe(false);
    expect(wrapper.get("[data-card-waiting]").text()).toContain(
      "Aguardando Lanches e Cafés",
    );
    // a estação que pede alguém é uma pílula; o Pronto mora no Popover dela
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    const ready = wrapper.get("[data-kitchen-ready]");
    expect(ready.text()).toBe("Pronto de Lanches");
    await ready.trigger("click");
    expect(wrapper.emitted("station-ready")).toEqual([["lanches"]]);
  });

  it("papel incerto: o Reimprimir mora na pílula da estação", async () => {
    const wrapper = mountCard(
      card({
        kitchen: kitchen([
          station({
            station_ref: "lanches",
            station_name: "Lanches",
            prints: true,
            state: "pending",
            state_label: "na fila",
            paper_label: "não se sabe se imprimiu",
            paper_failed: true,
            paper_uncertain: true,
            can_mark_ready: true,
            can_reprint: true,
          }),
        ], "Falta Lanches"),
      }),
    );
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    const reprint = wrapper.get("[data-kitchen-reprint]");
    expect(reprint.text()).toBe("Reimprimir");
    await reprint.trigger("click");
    expect(wrapper.emitted("station-reprint")).toEqual([["lanches"]]);
  });

  it("quem a porta recusaria: o Reimprimir vem desligado, com o porquê", async () => {
    const reason = "Só quem opera a Cozinha, o Caixa ou os pedidos reimprime o papel.";
    const wrapper = mountCard(
      card({
        actions: [
          {
            ref: "station-reprint", label: "Reimprimir", enabled: false, reason, priority: "secondary",
            kind: "mutation", href: "", method: "POST", idempotency: "required", confirmation: {},
            payload_schema: { base_revision: "lido", expected_actor_id: 1 },
          },
        ] as OrderCardProjection["actions"],
        kitchen: kitchen([
          station({
            station_ref: "lanches",
            station_name: "Lanches",
            prints: true,
            state: "pending",
            state_label: "na fila",
            paper_label: "",
            can_mark_ready: true,
            can_reprint: true,
          }),
        ], "Falta Lanches"),
      }),
    );
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    const reprint = wrapper.get("[data-kitchen-reprint]");
    expect(reprint.attributes("disabled")).toBeDefined();
    // O porquê vai no `title` do botão (o UAlert de teste só repassa o `data-*`).
    await reprint.trigger("click");
    expect(wrapper.emitted("station-reprint")).toBeUndefined();
  });

  it("papel na bancada: sem Reimprimir na pílula", async () => {
    const wrapper = mountCard(
      card({
        kitchen: kitchen([
          station({
            station_ref: "lanches",
            station_name: "Lanches",
            prints: true,
            state: "pending",
            state_label: "na fila",
            paper_label: "impresso às 10:42",
            can_mark_ready: true,
            can_reprint: true,
          }),
        ], "Falta Lanches"),
      }),
    );
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    expect(wrapper.find("[data-kitchen-reprint]").exists()).toBe(false);
  });

  it("papel que nunca saiu (agente sem credencial no disparo): Reimprimir na pílula", async () => {
    const wrapper = mountCard(
      card({
        kitchen: kitchen([
          station({
            station_ref: "lanches",
            station_name: "Lanches",
            prints: true,
            state: "pending",
            state_label: "na fila",
            paper_label: "",
            can_mark_ready: true,
            can_reprint: true,
          }),
        ], "Falta Lanches"),
      }),
    );
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    await wrapper.get("[data-kitchen-reprint]").trigger("click");
    expect(wrapper.emitted("station-reprint")).toEqual([["lanches"]]);
  });

  it("pedido pronto: o Voltar para… mora no menu do pedido", async () => {
    const wrapper = mountCard(
      card({
        status: "ready",
        kitchen: kitchen([
          station({
            state: "done",
            state_label: "pronto",
            recall_ticket_pk: 7,
          }),
        ]),
      }),
    );
    expect(wrapper.find("[data-card-progress]").exists()).toBe(false);
    expect(wrapper.find("[data-card-recall]").exists()).toBe(false);
    await wrapper.get("[data-card-menu]").trigger("click");
    const recall = wrapper.get("[data-card-recall]");
    expect(recall.text()).toBe("Voltar para Cafés");
    await recall.trigger("click");
    expect(wrapper.emitted("station-recall")).toEqual([[7]]);
  });

  it("sem Cozinha no pedido: nada de bloco, e o ⋯ sem Voltar para…", async () => {
    const wrapper = mountCard(card());
    expect(wrapper.find("[data-card-progress]").exists()).toBe(false);
    await wrapper.get("[data-card-menu]").trigger("click");
    expect(wrapper.find("[data-card-recall]").exists()).toBe(false);
  });

  it("produção esperada: uma frase com o nome, sem porcentagem", () => {
    const wrapper = mountCard(
      card({
        awaiting_work_orders: [
          {
            ref: "WO-1",
            status: "planned",
            status_label: "Planejada",
            output_sku: "CRO",
            recipe_name: "Croissant",
            planned_qty: "12",
            finished_qty: "",
            progress_pct: 0,
          },
        ],
      }),
    );
    const line = wrapper.get("[data-card-progress]").text();
    expect(line).toBe("Produção de Croissant: não começou");
    expect(line).not.toContain("%");
  });

  it("posto de saída: mantém a densidade canônica padrão", async () => {
    const wrapper = mountCard(
      card({
        kitchen: kitchen(
          [
            station({
              station_ref: "lanches",
              station_name: "Lanches",
              prints: true,
              can_mark_ready: true,
            }),
          ],
          "Falta Lanches",
        ),
      }),
    );
    await wrapper.get('[data-card-notice="station-lanches"]').trigger("click");
    expect(
      wrapper.get("[data-kitchen-ready]").attributes("size"),
    ).toBeUndefined();
    expect(wrapper.get("[data-link]").classes()).not.toContain("min-h-action");
  });

  it("quem só expede: o código não abre o detalhe e o Atender some", () => {
    const wrapper = mountCard(card(), { canOpen: false });
    expect(wrapper.find("[data-link]").exists()).toBe(false);
    expect(wrapper.get("[data-card-code]").text()).toContain("A47");
    expect(wrapper.find('[aria-label="Atender este pedido"]').exists()).toBe(
      false,
    );
  });
});
