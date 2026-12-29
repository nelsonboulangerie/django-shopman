// O botão de expandir do cartão (dono, 29/12/2026: "poderia ter um botãozinho de expandir
// o card, que tal? mantém os cards uniformes e não exige abrir outra tela"). Uma regra só:
// se QUALQUER texto do cartão está cortado, o botão aparece; aberto, nada fica cortado.
// Só aquele cartão cresce, e a releitura do Painel não o fecha.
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
const ROOM = 300;
const BUTTON = 34;
const LONG = "texto comprido que não cabe na linha do cartão nem no celular nem na mesa";
let room = ROOM;
let resized: Array<() => void> = [];

function card(over: Partial<OrderCardProjection> = {}): OrderCardProjection {
  return {
    ref: "WEB-20260625-0007", status: "ready", status_label: "Pronto", channel_ref: "web",
    channel_name: "Loja online", customer_name: "Ana", created_at_iso: "", server_now_iso: "",
    timer_class: "timer-ok", items_summary: "2× Pão", items_count: 2, total_display: "R$ 15,00",
    fulfillment_label: "Entrega", fulfillment_type: "delivery", delivery_address: "Rua Pará, 456",
    change_label: "Troco: R$ 5", equipment_label: "", courier_status_label: "", actions: [],
    awaiting_work_orders: [], ifood_negotiations: [], ...over,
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
/** O cartão desfaz as três propriedades do corte em todo `truncate` de dentro dele. */
const isOpen = (w: VueWrapper) =>
  ["overflow-visible", "text-clip", "whitespace-normal"].every((rule) =>
    w.get("article").classes().includes(`[&_.truncate]:${rule}`));
const remeasure = async () => {
  resized.forEach((run) => run());
  await nextTick();
};

beforeEach(() => {
  room = ROOM;
  resized = [];
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized.push(callback); }
    observe() {}
    disconnect() {}
  });
  const natural = (el: Element) => (el.textContent ?? "").trim().length * LETTER;
  const wide = (value: number) => ({ width: value }) as DOMRect;
  vi.spyOn(Range.prototype, "getBoundingClientRect").mockImplementation(function (this: Range) {
    return wide(natural(this.startContainer as Element));
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const expand = this.closest("article")?.querySelector<HTMLElement>("[data-card-expand]");
    const taken = expand && expand.style.position !== "absolute" ? BUTTON : 0;
    return wide(Math.min(natural(this), room - taken));
  });
});
afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount();
  vi.restoreAllMocks();
});

// Cada campo cortado SOZINHO, nas duas formas do cartão. `false`: ali o texto não se corta
// (o resumo dos itens quebra a linha no celular) ou não aparece (o endereço na mesa).
const FIELDS: Array<{ name: string; over: Partial<OrderCardProjection>; phone: boolean; desk: boolean }> = [
  { name: "cliente", over: { customer_name: LONG }, phone: true, desk: true },
  { name: "endereço", over: { delivery_address: LONG }, phone: true, desk: false },
  { name: "troco", over: { change_label: LONG }, phone: true, desk: true },
  { name: "maquininha", over: { equipment_label: LONG }, phone: true, desk: true },
  { name: "itens", over: { items_summary: LONG }, phone: false, desk: true },
  { name: "situação do entregador", over: { courier_status_label: LONG }, phone: true, desk: false },
];
const TABLE = FIELDS.flatMap(({ name, over, phone, desk }) => [
  { name, over, where: "no celular", compact: false, cuts: phone },
  { name, over, where: "na mesa", compact: true, cuts: desk },
]);

describe("Cada texto cortado sozinho", () => {
  it.each(TABLE.filter((row) => row.cuts))("$name $where: o botão abre tudo e recolhe", async ({ over, compact }) => {
    const w = await draw({ card: card(over), compact });
    const other = await draw({ card: card({ ...over, ref: "WEB-20260625-0008" }), compact });
    expect(button(w).exists(), "o texto está cortado e não há como ver o resto").toBe(true);
    expect(button(w).attributes("aria-label")).toBe("Ver tudo");
    expect(button(w).classes(), "44 px de toque").toContain("after:size-11");
    expect(document.activeElement, "aparecer não rouba o foco").toBe(document.body);
    expect(isOpen(w)).toBe(false);

    await button(w).trigger("click");
    expect(button(w).attributes("aria-label")).toBe("Ver menos");
    expect(isOpen(w)).toBe(true);
    expect(isOpen(other), "o cartão vizinho não muda").toBe(false);
    expect(Object.keys(w.emitted()), "expandir não é ação do pedido").toEqual(["click"]);

    await button(w).trigger("click");
    expect(button(w).attributes("aria-label")).toBe("Ver tudo");
    expect(isOpen(w)).toBe(false);
  });

  it.each(TABLE.filter((row) => !row.cuts))("$name $where: não se corta ali, nada aparece", async ({ over, compact }) => {
    const w = await draw({ card: card(over), compact });
    expect(button(w).exists()).toBe(false);
  });
});

describe.each([{ where: "no celular", compact: false }, { where: "na mesa", compact: true }])("Cartão $where", ({ compact }) => {
  it("a releitura do Painel não fecha o que está aberto", async () => {
    const w = await draw({ card: card({ change_label: LONG }), compact });
    expect(button(w).exists()).toBe(true);
    await button(w).trigger("click");
    await w.setProps({ card: card({ change_label: `${LONG} de novo`, items_summary: "3× Pão" }) });
    await remeasure();
    expect(button(w).attributes("aria-label")).toBe("Ver menos");
    expect(isOpen(w)).toBe(true);
  });

  it("cabe, nada aparece; deixou de caber, aparece; voltou a caber, some", async () => {
    const w = await draw({ card: card(), compact });
    expect(button(w).exists()).toBe(false);
    // Só o texto mudou, sem ninguém avisar o botão.
    await w.setProps({ card: card({ change_label: LONG }) });
    await vi.waitFor(() => expect(button(w).exists(), "o texto mudou e não cabe mais").toBe(true));
    // Cabe na linha inteira, mas não ao lado do botão: não está cortado.
    room = LONG.length * LETTER;
    await remeasure();
    expect(button(w).exists()).toBe(false);
    // Uma fração de pixel a menos já leva reticências (407,016 em 405,672).
    room = LONG.length * LETTER - 0.4;
    await remeasure();
    expect(button(w).exists(), "faltou menos de 1 px").toBe(true);
  });

  it("o botão mora na linha de quem é o pedido, nunca na do código, do relógio ou do valor", async () => {
    for (const selecting of [false, true]) {
      const w = await draw({ card: card({ change_label: LONG }), compact, selecting });
      expect(button(w).exists()).toBe(true);
      const line = button(w).element.closest("div")!;
      expect(line.querySelector("[data-card-who]")).toBeTruthy();
      expect(line.textContent).not.toContain("0007");
      expect(line.textContent).not.toContain("R$ 15,00");
      expect(line.querySelector("[data-card-clock]")).toBeNull();
      // O que decide não tem a classe que corta: nem depende do botão.
      const first = w.get("[data-card-clock]").element.closest(".flex-wrap.items-baseline, .flex-wrap.items-center");
      expect(first?.textContent ?? "", "a linha do relógio quebra em vez de cortar").toContain("0007");
      expect(first!.querySelector(".truncate"), "nada nela se corta").toBeNull();
    }
  });
});
