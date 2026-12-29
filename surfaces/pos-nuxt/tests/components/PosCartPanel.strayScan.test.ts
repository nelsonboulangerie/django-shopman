import { readFileSync } from "node:fs";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { beforeEach, expect, it, vi } from "vitest";
import { defineComponent, h, reactive } from "vue";
import PosCartPanel from "~/components/PosCartPanel.vue";
const { log, say } = vi.hoisted(() => { const log: unknown[] = []; return { log, say: (message: string) => { log.push(message); } }; });
vi.mock("vue-sonner", async (importOriginal) => ({ ...(await importOriginal<object>()), toast: Object.assign(say, { info: say, error: () => {} }) }));
const [filter] = Object.values(import.meta.glob<{ usePosStrayScan: (enabled: () => boolean) => void }>("../../app/composables/usePosStrayScan.ts", { eager: true })); // no `main` não existe, e a prova falha na comanda
const PHRASE = "Isso não é quantidade. Para ler um código, toque na busca e passe de novo.";
const arrived = (event: KeyboardEvent) => { log.push(event.key); };
beforeEach(() => { vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date", "performance"] }); window.addEventListener("keydown", arrived); return () => { window.removeEventListener("keydown", arrived); vi.useRealTimers(); }; });
type Sale = { firing: boolean; saving: boolean; items: object[] };
type Step = string | number | ((sale: Sale) => void);
const row = (id: string, line = {}) => ({ line_id: id, sku: id, name: id, price_q: 300, qty: 2, notes: "", ...line });
async function play(steps: Step[], line: object, filtered = true) { // o que a venda recebeu, em ordem; número é pausa em ms
  log.length = 0;
  const state = reactive({ firing: false, saving: false, items: [row("Pão"), row("L", line)] });
  const heard = Object.fromEntries(["setQty", "addLike", "cancelInKitchen", "remove", "increment", "decrement"].map((name) => [`on${name[0]!.toUpperCase()}${name.slice(1)}`, (...args: unknown[]) => { log.push([name, ...args.filter((arg) => typeof arg !== "function")]); }]));
  const wrapper = await mountSuspended(defineComponent({ setup() {
    if (filtered) filter?.usePosStrayScan(() => true);
    useKitchenTicketScanner({ enabled: () => true });
    const action = { ref: "fire_tab", present: true, label: "Enviar", priority: "primary", enabled: true, reason: "", href: "/x" };
    return () => h(PosCartPanel, { total: { status: "confirmed", display: "" }, requiresTab: false, hasOpenTab: true, loading: false, fireAction: action, unfireAction: action, ...state, ...heard } as never);
  } }), { attachTo: document.body });
  for (const step of [...steps, 1500]) {
    if (typeof step === "number") vi.advanceTimersByTime(step);
    else if (typeof step === "function") { step(state); await wrapper.vm.$nextTick(); }
    else (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent("keydown", { key: step, bubbles: true, cancelable: true }));
  }
  wrapper.unmount(); return [...log];
}
const burst = (keys: string[], gap: number): Step[] => keys.flatMap((key) => [key, gap]);
const sent = { fired: true, kitchen_status: "pending", qty: 3 };
const at = (selector: string, ...events: string[]): Step => () => events.forEach((name) => document.querySelector(selector)!.dispatchEvent(new Event(name, { bubbles: name !== "focus" })));
const orders = (length: number): string[][] => (length ? orders(length - 1).flatMap((rest) => ["7", "k", "+", "-", "Enter", "CapsLock"].map((key) => [key, ...rest])) : [[]]);
const TYPED = orders(5).flatMap((keys, index) => burst(keys, [85, 100, 130][index % 3]!));
it.each([["por enviar", {}], ["na cozinha", sent]])("gente: toda ordem de cinco teclas faz o mesmo que sem o filtro, com a linha %s", async (_, line) => {
  expect(await play(TYPED, line)).toEqual(await play(TYPED, line, false));
}, 60_000);
it.each<[string, Step[]]>([
  ["toca na marca de outra linha", [at("[data-pos-line-mark=Pão]", "pointerdown", "click")]],
  ["toca em outra linha", [at("[data-item-select=Pão]", "pointerdown", "focus", "click")]],
  ["vai pelo Tab a outra linha", ["Tab", at("[data-item-select=Pão]", "focus")]],
  ["confirma com Enter", ["Enter"]],
])("gente digita 1 e %s 20, 40 ou 100 ms depois: igual a sem o filtro", async (_, gesture) => {
  for (const gap of [20, 40, 100]) {
    const steps = ["1", gap, ...gesture, 200, "5"];
    expect([gap, ...(await play(steps, sent))]).toEqual([gap, ...(await play(steps, sent, false))]);
  }
});
const CODES = ["7891", "7891234567895", "2001230003124"];
it.each([5, 20, 50].flatMap((gap) => [{ gap, line: {}, end: [] }, { gap, line: sent, end: ["Enter"] }]))("leitor a $gap ms por tecla, com $end no fim: a comanda não muda e a tela diz a saída", async ({ gap, line, end }) => {
  expect(await play([...CODES.flatMap((code) => [...burst([...code, ...end], gap), 200]), "5"], line)).toEqual([...CODES.map(() => PHRASE), "5", expect.anything()]);
});
const CHANGES: Record<string, (sale: Sale) => void> = {
  "a cozinha fica ocupada": (sale) => { sale.firing = true; },
  "a venda começa a salvar": (sale) => { sale.saving = true; },
  "entra uma linha": (sale) => { sale.items = [...sale.items, row("Nova")]; },
  "a linha some": (sale) => { sale.items = sale.items.slice(0, 1); },
  "a linha muda": (sale) => { sale.items = [row("Pão"), row("L", { ...sent, qty: 9 })]; },
  "a tela põe o foco num campo": () => { document.querySelector("[data-pos-line-mark=Pão]")!.after(Object.assign(document.createElement("input"), { id: "campo" })); document.querySelector<HTMLElement>("#campo")!.focus(); },
};
it.each(Object.entries(CHANGES))("%s no meio da leitura, em qualquer posição: nada é solto, e a comanda não muda", async (_, change) => {
  for (const place of [1, 2, 3, 4, 5]) {
    const code = burst([..."7891234567895", "Enter"], 10);
    expect([place, ...(await play([...code.slice(0, 2 * place), change, ...code.slice(2 * place)], {}))]).toEqual([place, PHRASE]);
  }
});
it("letra ou sinal: a rajada inteira é igual a sem o filtro, com a Via Cozinha junto", async () => {
  for (const code of ["KT-1234-ABCDEFGHIJ", "A1", "ABCD", "789A123456", "-12", "+7891234", ".7891234567895", "12.5"]) {
    for (const line of [{}, { ...sent, qty: 2 }]) expect([code, ...(await play(burst([...code, "Enter"], 10), line))]).toEqual([code, ...(await play(burst([...code, "Enter"], 10), line, false))]);
  }
});
it("a tela da venda liga o filtro à comanda", () => { expect(readFileSync("app/pages/index.vue", "utf8")).toContain("usePosStrayScan(() => saleOpen.value)"); });
