// O "Pronto" da estação, o "Voltar para…" e o "Dispensar" do lembrete respeitam o `enabled`
// da projeção (DEV-2026-1398): quem a porta recusaria vê o botão desligado, com o porquê, no
// cartão, na Fila e no ⋮, nunca a recusa depois do toque (o #5452 fez o mesmo no "Reimprimir").
import { computed, ref } from "vue";
import { mount, type VueWrapper } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import type { Action } from "../../app/generated/ordersContract";
import type { OrderCardProjection } from "../../app/types/orders";

const nowMs = ref(Date.parse("2026-12-17T15:00:00Z"));
vi.stubGlobal("computed", computed);
vi.stubGlobal("useNowTick", () => nowMs);
const { default: OrderCard } = await import("../../app/components/OrderCard.vue");
const { default: QueueView } = await import("../../app/components/QueueView.vue");

const READY_REFUSAL = "Só quem opera a Cozinha, o Caixa ou os pedidos marca a estação.";
const RECALL_REFUSAL = "Só quem opera a Cozinha ou os pedidos devolve à estação.";
const DISMISS_REFUSAL = "Só quem gerencia pedidos dispensa o lembrete.";

/** A ação como a projeção manda para quem a porta recusaria. */
const refused = (ref_: string, reason: string): Action => ({
  ref: ref_, kind: "mutation", label: ref_, priority: "secondary", enabled: false, reason, href: "",
  method: "POST", idempotency: "required", confirmation: {},
  payload_schema: { base_revision: "lido", expected_actor_id: 1 },
});

const lanches = {
  station_ref: "lanches", station_name: "Lanches", prints: true, state: "pending", state_label: "na fila",
  paper_label: "impresso às 14:50", paper_failed: false, paper_uncertain: false, cancelled_items: 0,
  can_mark_ready: true, can_reprint: false, recall_ticket_pk: null,
};

function card(over: Partial<OrderCardProjection> = {}): OrderCardProjection {
  return {
    ref: "WEB-20261217-A47", status: "preparing", status_label: "Em preparo", channel_ref: "web",
    channel_name: "Loja online", channel_icon: "language", customer_name: "Ana",
    created_at_iso: "2026-12-17T14:40:00Z", clock_since_iso: "", server_now_iso: "", elapsed_seconds: 1200,
    timer_class: "timer-ok", items_summary: "2× Pão", items_count: 2, total_display: "R$ 15,00",
    fulfillment_label: "Retirada", fulfillment_type: "pickup", delivery_address: "",
    can_confirm: false, can_advance: false, next_status: "", payment_method: "cash", payment_method_label: "Dinheiro",
    payment_status: "captured", payment_pending: false, can_settle_delivery_cash: false,
    ifood_cancellation_notice: "", ifood_schedule_label: "", ifood_remote_ahead_label: "", ifood_negotiations: [],
    fiscal_status: "", has_customer_note: false, is_gift: false, gift_has_recipient: false, assigned_operator: "",
    awaiting_work_orders: [], confirmation_deadline_iso: "", confirmation_action: "", attention: "",
    attention_since_iso: "", goal_minutes: 0, goal_label: "", actions: [], undo: null,
    kitchen: { order_pk: 42, stations: [{ ...lanches }], missing_label: "Falta Lanches" },
    ...over,
  } as OrderCardProjection;
}

const reminder = { since_iso: "2026-12-17T14:40:00Z", due_at_iso: "2026-12-17T14:50:00Z", since_basis: "kds", short_ref: "A47" };

/** A ação que a tela entrega ao aviso: o `UAlert` de verdade faz `v-bind` dela no botão (o
 *  `title` chega lá); o harness desenha só o rótulo, os `data-*` e o `disabled`. */
type Item = Record<string, unknown>;
const alertAction = (w: VueWrapper, match: (action: Item) => boolean) =>
  w.findAllComponents({ name: "NuxtAlert" }).flatMap((alert) => alert.props("actions") as Item[]).find(match);

/** O item entregue ao ⋮ do kit, que escreve o `reason` embaixo do item desligado. */
const menuItem = (w: VueWrapper, hook: string) =>
  (w.findComponent({ name: "OperatorMoreMenu" }).props("items") as Item[]).flat().find((item) => hook in item);

const mountCard = (c: OrderCardProjection) =>
  mount(OrderCard, { props: { card: c }, global: { stubs: { Icon: true, NuxtLink: { template: "<a><slot /></a>" } } } });

const queueStubs = {
  Icon: true, NuxtIcon: true, NuxtKbd: true, NuxtAccordion: true, OperatorCountChip: true, ChannelQueueSignal: true,
  NuxtEmpty: { template: "<p />" }, NuxtPageCard: { template: "<article><slot /></article>" },
  NuxtLink: { props: ["to"], template: '<a :href="to"><slot /></a>' },
  OrderCardMenu: { template: "<span data-card-menu />" },
};
const mountQueue = (c: OrderCardProjection) =>
  mount(QueueView, {
    props: {
      cards: [c], awareness: null, nowMs: nowMs.value, focusRef: "", isBusy: () => false, actionError: () => "",
      canOpen: true,
    },
    global: { stubs: queueStubs },
  });

describe("cartão do Gestor: quem a porta recusaria vê o botão desligado", () => {
  it("o Pronto da estação vem desligado, com o porquê, e o toque não sai", async () => {
    const w = mountCard(card({ actions: [refused("station-ready", READY_REFUSAL)] }));
    await w.get('[data-card-notice="station-lanches"]').trigger("click");
    const ready = w.get("[data-kitchen-ready]");

    expect(ready.attributes("disabled")).toBeDefined();
    expect(alertAction(w, (a) => "data-kitchen-ready" in a)?.title).toBe(READY_REFUSAL);
    await ready.trigger("click");
    expect(w.emitted("station-ready")).toBeUndefined();
  });

  it("o Voltar para Lanches no ⋮ vem desligado, com o porquê, e o toque não sai", async () => {
    const w = mountCard(card({
      status: "ready",
      actions: [refused("station-recall", RECALL_REFUSAL)],
      kitchen: {
        order_pk: 42, missing_label: "",
        stations: [{ ...lanches, state: "done", state_label: "pronto", can_mark_ready: false, recall_ticket_pk: 7 }],
      },
    }));
    await w.get("[data-card-menu]").trigger("click");
    const recall = w.get("[data-card-recall]");

    expect(recall.text()).toBe("Voltar para Lanches");
    expect(recall.attributes("disabled")).toBeDefined();
    expect(menuItem(w, "data-card-recall")?.reason).toBe(RECALL_REFUSAL);
    await recall.trigger("click");
    expect(w.emitted("station-recall")).toBeUndefined();
  });

  it("o Dispensar do lembrete vem desligado, com o porquê, e o toque não sai", async () => {
    const w = mountCard(card({
      fulfillment_type: "delivery", courier_reminder: reminder,
      actions: [refused("courier-reminder-dismiss", DISMISS_REFUSAL)],
    }));
    await w.get('[data-card-notice="courier-reminder"]').trigger("click");
    const dismiss = w.get("[data-courier-reminder-dismiss]");

    expect(dismiss.attributes("disabled")).toBeDefined();
    expect(alertAction(w, (a) => "data-courier-reminder-dismiss" in a)?.title).toBe(DISMISS_REFUSAL);
    await dismiss.trigger("click");
    expect(w.emitted("action")).toBeUndefined();
  });

  it("quem pode: a ação com enabled ligado deixa o Pronto ligado, e o toque sai", async () => {
    const w = mountCard(card({ actions: [{ ...refused("station-ready", ""), enabled: true }] }));
    await w.get('[data-card-notice="station-lanches"]').trigger("click");
    await w.get("[data-kitchen-ready]").trigger("click");
    expect(w.emitted("station-ready")).toEqual([["lanches"]]);
  });
});

describe("Fila do Gestor: quem a porta recusaria vê o botão desligado", () => {
  it("o Pronto de Lanches da linha vem desligado, com o porquê, e o toque não sai", async () => {
    const w = mountQueue(card({
      attention: "station", attention_since_iso: "2026-12-17T14:50:00Z",
      actions: [refused("station-ready", READY_REFUSAL)],
    }));
    const ready = w.get("[data-queue-primary]");

    expect(ready.text()).toBe("Pronto de Lanches");
    expect(ready.attributes("disabled")).toBeDefined();
    expect(ready.attributes("title")).toBe(READY_REFUSAL);
    await ready.trigger("click");
    expect(w.emitted("station-ready")).toBeUndefined();
  });

  it("o Dispensar do lembrete no topo vem desligado, com o porquê, e o toque não sai", async () => {
    const w = mountQueue(card({
      fulfillment_type: "delivery", courier_reminder: reminder,
      actions: [refused("courier-reminder-dismiss", DISMISS_REFUSAL)],
    }));
    const dismiss = w.findAll("button").find((button) => button.text() === "Dispensar");

    expect(dismiss?.attributes("disabled")).toBeDefined();
    expect(alertAction(w, (a) => a.label === "Dispensar")?.title).toBe(DISMISS_REFUSAL);
    await dismiss?.trigger("click");
    expect(w.emitted("action")).toBeUndefined();
  });
});
