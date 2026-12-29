// O texto cortado do cartão (dono, 29/12/2026: "poderia ter um botãozinho de expandir o
// card, que tal? mantém os cards uniformes e não exige abrir outra tela"). O botão só
// existe quando o endereço ou o troco está de fato cortado; tocado, só aquele cartão
// mostra o texto inteiro, e a releitura do Painel não o fecha.
//
// O happy-dom não tem layout: a régua daqui dá a largura das linhas e a do texto (6 px por
// letra). A geometria de verdade, em 375 e 1366 px, é do `tests/e2e/cardExpand.spec.ts`.
import { mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, ref } from "vue";

import OrderCard from "../../app/components/OrderCard.vue";
import type { OrderCardProjection } from "../../app/types/orders";

vi.stubGlobal("computed", computed);
vi.stubGlobal("useNowTick", () => ref(0));

const LETTER = 6;
const BUTTON = 34;
let width = 0;
let resized: Array<() => void> = [];

const ADDRESS = "Rua das Palmeiras Imperiais, 1450, bloco B, apto 302, Jardim Higienópolis";
const CHANGE = "Troco para R$ 100,00: saíram R$ 38,50 da gaveta, voltam R$ 0,00";

function card(over: Partial<OrderCardProjection> = {}): OrderCardProjection {
  return {
    ref: "WEB-20260625-0007", status: "ready", status_label: "Pronto", channel_ref: "web",
    channel_name: "Loja online", customer_name: "Ana", created_at_iso: "", server_now_iso: "",
    timer_class: "timer-ok", items_summary: "2× Pão", items_count: 2, total_display: "R$ 15,00",
    fulfillment_label: "Entrega", fulfillment_type: "delivery", delivery_address: "Rua Pará, 456",
    change_label: "", actions: [], awaiting_work_orders: [], ifood_negotiations: [], ...over,
  } as OrderCardProjection;
}

const stubs = { Icon: true, NuxtLink: { template: "<a><slot /></a>" } };
const wrappers: VueWrapper[] = [];
async function draw(props: Record<string, unknown>) {
  const w = mount(OrderCard, { props, global: { stubs }, attachTo: document.body });
  wrappers.push(w);
  await nextTick();
  return w;
}
const button = (w: VueWrapper) => w.find("[data-card-expand]");
/** As linhas do endereço e do troco, cada uma com o corte ligado ou não. */
const isCut = (w: VueWrapper) =>
  w.findAll("[data-card-address] span, [data-change-label] span, [data-card-detail]")
    .map((line) => line.classes().includes("truncate"));

beforeEach(() => {
  resized = [];
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized.push(callback); }
    observe() {}
    disconnect() {}
  });
  const taken = (el: Element) => (el.nextElementSibling?.matches("[data-card-expand]") ? BUTTON : 0);
  const natural = (el: Element) => (el.textContent ?? "").trim().length * LETTER;
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (this: HTMLElement) {
    return natural(this);
  });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    if (!this.matches("[data-expand-text]")) return width - taken(this);
    return Math.min(natural(this), width - taken(this.closest("div")!));
  });
});
afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount();
  vi.restoreAllMocks();
});

const SHAPES = [
  { name: "375 px, o cartão do celular", compact: false, room: 290, long: { delivery_address: ADDRESS } },
  { name: "375 px, só o troco cortado", compact: false, room: 290, long: { change_label: CHANGE } },
  { name: "1366 px, o cartão enxuto da mesa", compact: true, room: 330, long: { change_label: CHANGE } },
];

describe.each(SHAPES)("Cartão do pedido a $name", ({ compact, room, long }) => {
  beforeEach(() => { width = room; });

  it("cortado, mostra o botão com nome e alvo de 44 px; tocado, só este cartão cresce, e recolhe", async () => {
    const w = await draw({ card: card(long), compact });
    const other = await draw({ card: card({ ...long, ref: "WEB-20260625-0008" }), compact });
    expect(button(w).exists(), "o texto está cortado e não há como ver o resto").toBe(true);
    expect(button(w).attributes("aria-label")).toBe("Ver endereço e troco inteiros");
    expect(button(w).classes()).toEqual(expect.arrayContaining(["min-h-11", "min-w-11"]));
    expect(button(w).attributes("aria-expanded")).toBe("false");
    expect(document.activeElement, "aparecer não rouba o foco").toBe(document.body);
    expect(isCut(w)).not.toContain(false);

    await button(w).trigger("click");
    expect(button(w).attributes("aria-expanded")).toBe("true");
    expect(isCut(w)).not.toContain(true);
    expect(isCut(other), "o cartão vizinho não muda").not.toContain(false);
    expect(w.emitted(), "expandir não é ação do pedido").toEqual({ click: expect.anything() });

    await button(w).trigger("click");
    expect(button(w).attributes("aria-expanded")).toBe("false");
    expect(isCut(w)).not.toContain(false);
  });

  it("a releitura do Painel não fecha o que está aberto", async () => {
    const w = await draw({ card: card(long), compact });
    expect(button(w).exists()).toBe(true);
    await button(w).trigger("click");
    await w.setProps({ card: card({ ...long, status_label: "Pronto há 2 min" }) });
    resized.forEach((run) => run());
    await nextTick();
    expect(button(w).attributes("aria-expanded")).toBe("true");
    expect(isCut(w)).not.toContain(true);
  });

  it("cabe, nada aparece; deixou de caber, aparece; voltou a caber, some", async () => {
    const w = await draw({ card: card(compact ? { change_label: "Troco para R$ 50,00" } : {}), compact });
    expect(button(w).exists()).toBe(false);
    await w.setProps({ card: card(long) });
    await nextTick();
    expect(button(w).exists(), "o texto mudou e não cabe mais").toBe(true);
    // Cabe na linha inteira, mas não ao lado do botão: não está cortado.
    width = Math.max(ADDRESS.length, CHANGE.length) * LETTER + 1;
    resized.forEach((run) => run());
    await nextTick();
    expect(button(w).exists()).toBe(false);
  });
});

it("no cartão enxuto, o andamento cortado sem troco não ganha o botão", async () => {
  width = 60;
  const w = await draw({ card: card({ trip_with: ["WEB-20260625-0008"] }), compact: true });
  expect(w.find("[data-card-detail]").exists()).toBe(true);
  expect(button(w).exists()).toBe(false);
});
